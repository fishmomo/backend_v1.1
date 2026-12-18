"""Run with python -B -m unittest -v test_regressions (HTTP tests need httpx)."""
import asyncio
import base64
from dataclasses import replace
from datetime import datetime, timedelta
import hashlib
import hmac
import json
import os
from pathlib import Path
import runpy
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import app
import auth
import config
import readers
from aligner import align_one_time
from models import TrackRecord
from store import InMemoryStore


class AuthRegressionTests(unittest.TestCase):
    def setUp(self):
        self.users = [{'username': 'test', 'password_hash': auth.hash_password('test-password'),
                       'role': 'full', 'display_name': 'Test'}]
        self.override = patch.object(config, 'AUTH_USERS', self.users)
        self.override.start()
        self.addCleanup(self.override.stop)

    def test_default_and_legacy_keys_are_random(self):
        for value in ('', 'change-this-local-session-secret'):
            with self.subTest(value=value), patch.dict(os.environ, BACKEND_AUTH_SECRET_KEY=value):
                first = runpy.run_path(str(Path(config.__file__)))['AUTH_SECRET_KEY']
                second = runpy.run_path(str(Path(config.__file__)))['AUTH_SECRET_KEY']
                self.assertNotEqual(first, second)
                self.assertNotEqual(first, 'change-this-local-session-secret')
                self.assertGreaterEqual(len(first), 32)

    def test_explicit_key_is_preserved(self):
        with patch.dict(os.environ, BACKEND_AUTH_SECRET_KEY='private-test-key'):
            self.assertEqual(runpy.run_path(str(Path(config.__file__)))['AUTH_SECRET_KEY'],
                             'private-test-key')

    def test_old_public_key_forgery_is_rejected(self):
        payload = base64.urlsafe_b64encode(json.dumps({
            'username': 'test', 'role': 'full', 'exp': int(time.time()) + 60,
        }).encode()).decode().rstrip('=')
        signature = hmac.new(b'change-this-local-session-secret', payload.encode(), hashlib.sha256).hexdigest()
        self.assertIsNone(auth.verify_session_token(f'{payload}.{signature}'))

    def test_removed_user_and_role_change_apply_to_session(self):
        token = auth.create_session_token(auth.authenticate('test', 'test-password'))
        self.assertEqual(auth.verify_session_token(token)['role'], 'full')
        self.users[0]['role'] = 'lite'
        self.assertEqual(auth.verify_session_token(token)['role'], 'lite')
        self.assertNotIn('view_all', auth.verify_session_token(token)['permissions'])
        self.users.clear()
        self.assertIsNone(auth.verify_session_token(token))
        self.assertIsNone(auth.verify_session_token(auth.create_session_token(
            {'username': 'unknown', 'role': 'full'})))

    def test_expired_and_tampered_sessions_are_rejected(self):
        user = auth.authenticate('test', 'test-password')
        with patch.object(config, 'SESSION_TTL_SECONDS', -1):
            self.assertIsNone(auth.verify_session_token(auth.create_session_token(user)))
        token = auth.create_session_token(user)
        payload, signature = token.split('.')
        self.assertIsNone(auth.verify_session_token(f'{payload}x.{signature}'))

    def test_login_cookie_and_permission_filtering(self):
        # Mock polling before lifespan starts; never read business files here.
        with patch('app.poll_all_sources', new=AsyncMock(return_value={})), \
                patch.object(app, 'store', InMemoryStore()), TestClient(app.app) as client:
            self.assertEqual(client.get('/api/me').status_code, 401)
            self.assertEqual(client.post('/api/login', json={
                'username': 'test', 'password': 'wrong'}).status_code, 401)
            self.assertEqual(client.post('/api/login', json={
                'username': 'test', 'password': 'test-password'}).status_code, 200)
            self.assertEqual(client.get('/api/me').json()['role'], 'full')
            self.users[0]['role'] = 'lite'
            self.assertEqual(client.get('/api/me').json()['role'], 'lite')
            self.assertEqual(client.get('/api/local-radar/latest').status_code, 403)
            self.users.clear()
            self.assertEqual(client.get('/api/me').status_code, 401)

    def test_mwr_history_is_sorted_and_permission_checked(self):
        source_store = InMemoryStore()
        for minute in (4, 0, 2):
            timestamp = datetime(2026, 4, 23, 10, minute)
            source_store.mwr_store[timestamp] = SimpleNamespace(
                sur_tem=minute, sur_hum=90, cloud_base_km=1,
                vint_mm=2, lqint_mm=0.1,
            )
        with patch('app.poll_all_sources', new=AsyncMock(return_value={})), \
                patch.object(app, 'store', source_store), TestClient(app.app) as client:
            self.assertEqual(client.get('/api/mwr/history').status_code, 401)
            self.assertEqual(client.post('/api/login', json={
                'username': 'test', 'password': 'test-password'}).status_code, 200)
            rows = client.get('/api/mwr/history').json()
            self.assertEqual([row['time'] for row in rows], [
                '2026-04-23T10:00:00', '2026-04-23T10:02:00', '2026-04-23T10:04:00',
            ])
            self.users[0]['role'] = 'lite'
            self.assertEqual(client.get('/api/mwr/history').status_code, 403)


class PipelineRegressionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.paths = {f'{name}_file': root / f'{name}.csv'
                      for name in ('track', 'scdp', 'icfp', 'mwr')}
        self.time = '2026-04-23T10:00:00'
        self.mwr_header = ['Record', 'DateTime', '10', 'SurTem(C)', 'SurHum(%)',
                           'CloudBase(km)', 'Vint(mm)', 'Lqint(mm)'] + [
                               readers._km_col_name(level) for level in config.MWR_LEVELS_M]
        self.scdp_header = ['Times', 'Number Conc (#/cm^3)', 'LWC (g/m^3)', 'MVD (um)', 'ED (um)'] + [
            f'CDP Bin {i}' for i in range(1, 31)]
        for path in self.paths.values():
            path.write_text('', encoding='utf-8')
        self.append('mwr', [','.join(self.mwr_header)])
        self.append('scdp', [','.join(self.scdp_header)])
        self.append('track', ['0,0,20260423,10:00:00,110,30,1000,0,0,0,0,0,0,20,90,0'])
        self.store = InMemoryStore(max_history_seconds=0)
        self.broadcast = AsyncMock()
        for override in (
            patch('readers.get_runtime_data_source', return_value=self.paths),
            patch.object(config, 'ALLOW_SIMULATED_FALLBACK', False),
            patch.object(app, 'store', self.store),
            patch.object(app, 'ALIGN_DELAY_SEC', 0),
            patch.object(app.manager, 'broadcast', self.broadcast),
        ):
            override.start()
            self.addCleanup(override.stop)

    def append(self, name, lines):
        with self.paths[f'{name}_file'].open('a', encoding='utf-8') as stream:
            stream.write('\n'.join(lines) + '\n')

    def mwr_row(self, profile_type):
        return ','.join(['1', self.time.replace('T', ' '), str(profile_type), '20', '90', '1', '2', '0.1'] +
                        [str(profile_type)] * len(config.MWR_LEVELS_M) + ['0'] * 20)

    def cycle(self):
        async def stop(_):
            raise asyncio.CancelledError()
        async def run():
            with patch.object(app.asyncio, 'sleep', stop):
                try:
                    await app.background_loop()
                except asyncio.CancelledError:
                    pass
        asyncio.run(run())

    def test_mwr_split_across_polls_completes_and_broadcasts(self):
        self.append('mwr', [self.mwr_row(11), self.mwr_row(12)])
        self.cycle()
        first = self.store.latest_aligned()
        self.assertEqual(first.mwr.status, 'partial')
        self.assertEqual(first.mwr.data['temperature_profile'][0], 11)
        self.broadcast.reset_mock()
        self.cycle()
        self.broadcast.assert_not_awaited()
        self.append('mwr', [self.mwr_row(13), self.mwr_row(14)])
        self.cycle()
        frame = self.store.latest_aligned()
        self.assertEqual(frame.mwr.status, 'ok')
        for field, value in [('temperature_profile', 11), ('vapor_density_profile', 12),
                             ('humidity_profile', 13), ('liquid_water_profile', 14)]:
            self.assertEqual(frame.mwr.data[field][0], value)
        self.assertFalse(self.store.mwr_pending)
        self.broadcast.assert_awaited_once()
        self.assertEqual(self.broadcast.call_args.args[0], frame.to_dict())

    def test_mwr_partial_improves_before_completion(self):
        self.append('mwr', [self.mwr_row(11)])
        self.cycle()
        self.append('mwr', [self.mwr_row(12)])
        self.cycle()
        frame = self.store.latest_aligned()
        self.assertEqual(frame.mwr.status, 'partial')
        self.assertEqual(frame.mwr.data['temperature_profile'][0], 11)
        self.assertEqual(frame.mwr.data['vapor_density_profile'][0], 12)

    def test_complete_mwr_same_poll_preserves_hold_window(self):
        for clock in ('10:00:05', '10:00:16'):
            self.append('track', [f'0,0,20260423,{clock},110,30,1000,0,0,0,0,0,0,20,90,0'])
        self.append('mwr', [self.mwr_row(kind) for kind in (11, 12, 13, 14)])
        self.cycle()
        frames = list(self.store.aligned_store.values())
        self.assertEqual([frame.mwr.status for frame in frames], ['ok', 'stale_hold', 'missing'])
        self.assertEqual(frames[1].mwr.age_sec, 5)
        self.assertFalse(self.store.mwr_pending)

    def test_mwr_alignment_uses_latest_observation_when_records_arrive_out_of_order(self):
        self.append('mwr', [self.mwr_row(kind) for kind in (11, 12, 13, 14)])
        self.cycle()
        original = self.store.mwr_store[datetime.fromisoformat(self.time)]
        earliest = original.time
        middle = earliest + timedelta(minutes=2)
        latest = earliest + timedelta(minutes=4)
        self.store.mwr_store.clear()
        for timestamp in (latest, earliest, middle):
            self.store.put_mwr(replace(original, time=timestamp))
        track_time = middle + timedelta(seconds=5)
        self.store.put_track(TrackRecord(track_time, 110, 30, 1000), arrival_at=track_time)
        frame = align_one_time(track_time, self.store)
        self.assertEqual(frame.mwr.source_time, middle.isoformat())
        self.assertEqual(frame.mwr.age_sec, 5)

    def test_scdp_late_arrival_updates_same_second_only(self):
        self.append('track', ['0,0,20260423,10:00:01,110,30,1000,0,0,0,0,0,0,20,90,0'])
        self.cycle()
        self.assertTrue(all(frame.scdp.status == 'missing' for frame in self.store.aligned_store.values()))
        self.broadcast.reset_mock()
        self.append('scdp', [','.join(['2026/04/23 10:00:00', '1', '2', '3', '4'] + ['5'] * 30)])
        self.cycle()
        frames = list(self.store.aligned_store.values())
        self.assertEqual(frames[0].scdp.status, 'ok')
        self.assertEqual(frames[1].scdp.status, 'missing')
        self.broadcast.assert_awaited_once()
        payload = self.broadcast.call_args.args[0]
        self.assertEqual(payload, frames[0].to_dict())
        lite = {'role': 'lite', 'permissions': auth.role_permissions('lite')}
        self.assertEqual(app._frame_for_user(payload, lite)['scdp']['status'], 'hidden')
        self.broadcast.reset_mock()
        self.cycle()
        self.broadcast.assert_not_awaited()

    def test_pending_groups_follow_history_limit_and_reset(self):
        self.store.max_history_seconds = 1
        self.append('mwr', [self.mwr_row(11)])
        self.cycle()
        later = self.mwr_row(12).replace('10:00:00', '10:00:01')
        self.append('mwr', [later])
        self.cycle()
        self.assertEqual(len(self.store.mwr_pending), 1)
        self.assertEqual(set(self.store.mwr_pending), set(self.store.mwr_store))
        self.store.reset()
        self.assertFalse(self.store.mwr_pending)


if __name__ == '__main__':
    unittest.main()
