# 前端设计 | BY Weather Backend v1.1

> 文档版本：1.0  
> 相关文件：`frontend/index.html`、`frontend/styles.css`、`frontend/app.js`

## 技术形态

前端是无构建链的静态页面：

- `index.html`：页面骨架。
- `styles.css`：指挥界面样式。
- `app.js`：状态、接口、地图、图表、交互逻辑。

第三方能力：

- Leaflet：地图、轨迹、瓦片、图层、测距、锚点。
- ECharts：时序图、粒子谱、廓线、饱和区。

## 页面结构

页面由三块组成：

| 区域 | 说明 |
| --- | --- |
| 顶部状态栏 | WebSocket 状态、模式、最新时间、日期、历史回放范围。 |
| 左侧控制栏 | 时间窗口、回放点间隔、地图图层、雷达/卫星、测距、锚点、区域边界、粒子谱显示。 |
| 主工作区 | 中央地图与时序图，右侧 MWR/SCDP/ICFP 图表。 |

登录后前端会调用 `/api/me` 获取当前账号和权限：

- `full` 角色显示完整三列指挥界面：左控制栏、中央地图/时序图、右侧传感器图表。
- `lite` 角色参考 `backend_lite` 的地图态势界面，给 `.dashboard` 添加 `dashboard-lite`、给 `.center-stack` 添加 `center-stack-lite`，隐藏时序图和右侧传感器图表，并让航线/卫星地图扩大填充原时序图和右侧图表区域；CSS 对 lite 下的图表区域有兜底隐藏规则，窗口缩小时右侧数据窗口也不能露出。
- `lite` 角色隐藏本地云雷达相关 UI，包括总开关、PPI、RPI、云雷达透明度、地图状态控件和色标，不发起 `/api/local-radar/latest` 请求。本地云雷达控件在 CSS 初始状态下默认隐藏，仅当 `/api/me` 返回的权限包含 `view_local_radar` 后显示，避免 Lite 页面加载早期露出控件。
- 顶部账号显示使用登录用户名，例如 lite 账号显示为 `lite`。

主要容器：

- `#track-map`
- `#scdp-series-chart`
- `#icfp-series-chart`
- `#mwr-saturated-zone-chart`
- `#mwr-scalar-chart`
- `#scdp-bins-chart`
- `#icfp-bins-chart`
- MWR 温度/湿度/水汽密度/液态水廓线图表。

## 前端状态

`app.js` 使用单一 `state` 对象维护运行状态。典型字段包括：

- WebSocket 连接状态。
- 最新对齐帧。
- 历史帧列表。
- 实时/回放模式。
- 回放索引和播放间隔。
- 地图配置。
- 雷达与 Himawari 图层状态。
- 重要点位与路径。
- 测距、锚点、区域边界。
- 图表显示开关。

DOM 引用集中在 `dom` 对象，图表实例集中在 `charts` 对象。

## 数据入口

前端启动时主要调用：

- `/api/map-config`
- `/api/data-source`
- `/api/local-radar/latest?product=PPI`（仅具备本地云雷达权限时请求）
- `/api/local-radar/latest?product=RPI`（仅具备本地云雷达权限时请求）
- `/api/history`
- `/api/latest`
- `/api/important-points`
- `/api/me`
- `/ws/realtime`

实时模式下，WebSocket 新帧会进入历史数组并刷新地图与图表，左侧“历史长度”默认 10min，需点击旁边确认按钮后生效；“回放点间隔”默认 10s，也使用独立确认按钮。回放模式下，用户通过 slider、播放按钮或地图历史点选取历史帧；历史回放不再按 60min 截断，进入历史模式、播放历史或点击历史航迹点时，详细观测时间轴统一加载当前选中时刻附近 20min。

Track、SCDP、ICFP、MWR 的接口时间是无时区后缀的当地时间，前端按原字段显示日期和时分秒，不做时区换算。带时区信息的外部时间按北京时间显示。

admin/full 图表权限下，中部地图下方的时序图区域可上下折叠，右侧传感器图表区域可左右折叠。折叠状态只影响当前前端页面，不写入配置；折叠后地图区域通过 CSS grid 自动扩展，并在状态变化后触发地图和图表 resize。

“过冷水汽饱和区识别”标题由面板 header 承担，ECharts 内部 `title.show=false`，避免图内标题挤占绘图区。该图的 legend 与绘图区距离由 `frontend/app.js` 顶部常量控制：`MWR_ZONE_VISUAL_MAP_TOP` 控制 legend 顶部位置，`MWR_ZONE_GRID_TOP` 控制绘图区顶部位置，`MWR_ZONE_GRID_BOTTOM` 控制绘图区底部留白。

full 和 lite 账号都显示数据日期、架次与机型输入。点击“应用日期”后前端调用 `/api/data-source`，清空当前已加载历史帧、回放缓存和地图轨迹，再重新拉取状态、地图配置和历史数据。该选择只在当前进程内生效，重启后恢复 `config.py` 默认日期、架次和机型。

## 地图图层

Leaflet 地图包含：

| 图层 | 来源 |
| --- | --- |
| 飞行轨迹 | `AlignedFrame.track.data.lon/lat` |
| 当前飞机位置 | 最新或回放选中帧 |
| 离线瓦片 | `/tiles/{z}/{x}/{y}.png` |
| 在线 OSM | `MAP_ONLINE_URL_TEMPLATE` |
| 在线卫星底图 | `MAP_SATELLITE_URL_TEMPLATE` |
| RainViewer 雷达 | 前端根据 `/api/map-config` 获取参数后加载 |
| RainViewer coverage | 雷达覆盖范围辅助层 |
| 本地云雷达 PPI/RPI | `/api/local-radar/latest` 返回的极坐标径向数据，Canvas 叠加，PPI 在下层，RPI 在上层 |
| Himawari | `/api/himawari/latest` 返回的 JMA tile 模板 |
| 重要点位/路径 | `/api/important-points` |
| 雷达探测范围 | 点位 `coverage_radii_km` 渲染同心圆，`azimuth_sector_count` 渲染方位角径向线，`coverage_color` 控制覆盖层颜色。 |
| 测距线 | 用户点击生成 |
| 锚点 | 用户点击生成 |
| 区域边界 | 用户输入经纬度边界生成 |

测距终点及鼠标预览标签显示“本段距离 / 累计距离”；本段距离为上一测距点到当前点的距离，撤销测距点后重新计算。地图右上角状态仍显示累计距离。

锚点列表显示序号、四位小数经纬度、可编辑地名及到上一锚点的直线航程（首点 0 km）。地名由前端按需读取本地县级边界预填，未匹配时留空供手填，无需重启后端。CSV 按这五列导出并带 UTF-8 BOM；原 TXT 的字段与格式保持不变。县级边界查询使用项目内 `frontend/map_assets/china_counties/` 的 5° 网格文件，由共享库 `python_qixianglianxi_shp_china_qu_china_quji.shp` 转换，按用户确认的 WGS84 经纬度处理，几何做约 0.0001° 简化；边界附近的预填结果应人工核对。

“导入预设航迹 TXT/CSV”读取本页面导出的五列文件，按行顺序恢复编号锚点与连线，并定位到路线范围。导入前校验所有经纬度，成功后替换当前锚点，实时 Track 航迹不受影响；CSV 地名直接恢复，TXT 地名按本地县级边界补填。文件没有时间字段，因此仅重绘静态预设路线，不参与时间回放。地图左上角显示鼠标所在位置的经纬度（四位小数），鼠标移出地图时清空坐标。

`app.js` 为 RainViewer、本地云雷达、Himawari、重要路径等建立了独立 pane，便于控制层级和点击穿透。地图业务图层从上到下为：锚点、测距、航迹/飞机、区域边界、本地云雷达、重要路径/固定路径、RainViewer 雷达、RainViewer 覆盖范围、Himawari。区域边界使用绑定到 `areaBoundaryPane` 的 SVG renderer；重要路径、固定路径、雷达探测范围圆周和方位角线使用绑定到 `importantPathPane` 的 SVG renderer；航迹线、飞机点和回放轨迹点使用绑定到 `trackPane` 的 Canvas renderer，避免 `preferCanvas` 下被瓦片图层盖住。PPI 与 RPI 同时开启时，前端分别请求最新数据并以 Canvas 绘制，绘制顺序固定为 PPI 先画、RPI 后画。

固定空域/重要路径默认不直接渲染，由左侧“现有空域”勾选框控制；勾选后显示 `reference/important_points.json` 中的固定空域、重要点位和重要路径。雷达探测范围圆周和方位角线额外受本地云雷达权限与“叠加本地云雷达”开关联动控制，lite 账号不会绘制该范围辅助线。

空域开关现分为“全部空域”“现有空域”“罗定空域”：现有组沿用 `reference/important_points.json`，罗定组由 `frontend/map_assets/luoding_airspace.json` 提供 KY01–KY11 边界，整组开关，边界不填充。全选框在仅启用一组时显示半选状态。`frontend/map_assets/airports.json` 提供四个静态机场点，以机场图标显示，点击可查看名称和经纬度；机场不参与初始地图自动缩放。两份地图资源由提供的 TXT/GBK CSV 转换而来，运行时无需访问原始 D 盘文件。

本地云雷达刷新机制：

- 页面加载 `/api/map-config` 后获得 `local_radar_refresh_seconds`，默认 20 秒。
- 若账号不具备 `view_local_radar` 权限，前端隐藏本地云雷达控件、状态控件和色标，不发起数据请求。
- 总开关关闭时移除本地云雷达图层，不发起读取。
- 总开关开启后，按已勾选产品分别请求 `/api/local-radar/latest?product=PPI`、`/api/local-radar/latest?product=RPI`。
- 定时刷新时，如果距离上次刷新不足配置间隔且已有图层，则跳过本轮请求。
- 切换总开关、PPI/RPI 开关时会强制刷新一次。
- 地图左下角状态显示当前读取到的产品和扫描时间，时间格式为 `HH:mm`。

## 图表

图表使用 ECharts，数据来自当前展示帧和历史帧。

| 图表 | 数据 |
| --- | --- |
| SCDP 时序 | 历史帧中 `scdp.data` 的数浓度、LWC、MVD、ED |
| ICFP 时序 | 历史帧中 `icfp.data` 的数浓度、LWC、MVD、ED |
| SCDP bins | 当前帧 `scdp.data.bins` |
| ICFP bins | 当前帧 `icfp.data.bins`，前端可限制展示数量 |
| MWR scalar | `sur_tem`、`sur_hum`、`cloud_base_km`、`vint_mm`、`lqint_mm` |
| MWR profiles | 温度、水汽密度、湿度、液态水廓线 |
| MWR saturated zone | `mwr.data.saturated_zone.zone_codes` 和区间信息 |

MWR 标量时间序列改用 `/api/mwr/history` 的原始观测时刻，15 秒刷新一次；每个观测周期绘制一个点，间隔不超过 4 分钟的相邻点连线，超过 4 分钟的真实缺口断线。其余 Track 对齐图表和 MWR 廓线仍使用对齐帧。锚点的圆圈大小与“编号字号”分别控制，字号默认 12 px，可在 8–24 px 范围内调整并立即更新已有点。

## 状态语义

前端必须尊重后端模块状态：

- `ok`：正常实时数据。
- `missing`：无可用数据，显示缺测或占位。
- `partial`：MWR 部分廓线齐全，需提示不完整。
- `stale_hold`：MWR 使用保持窗口内旧数据，需展示源时间或年龄。

## 前端维护建议

1. 新增后端字段时，先确认 `AlignedFrame.to_dict()` 输出，再更新前端解析。
2. 新增图层时，复用现有 pane 和开关模式，避免散落全局变量。
3. 新增图表时，把 DOM、chart 实例、渲染函数和 resize 逻辑一起补齐。
4. 保持静态前端无构建链，除非明确决定迁移到模块化框架。
