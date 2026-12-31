<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/branding/mac-media-assets-logo-dark.webp" />
    <source media="(prefers-color-scheme: light)" srcset="assets/branding/mac-media-assets-logo.webp" />
    <img src="assets/branding/mac-media-assets-logo.webp" alt="Med Auto Cast Assets logo" width="132" decoding="async" />
  </picture>
</p>

<p align="center"><a href="./README.en.md">English</a> | <strong>中文</strong></p>

<h1 align="center">Med Auto Cast Assets</h1>

**为医学科普动画准备角色、场景、结构与声音。**

Med Auto Cast Assets 是面向医生、健康教育工作者和医学内容创作者的公开素材库，也是 [Med Auto Cast（MAC）](https://github.com/gaofeng21cn/med-autocast) 的配套素材库。这里有手绘拼贴纸件、可分层的医学结构、人物动作、生活道具、配乐与拟音，帮助你从已有素材开始，把时间用在故事和画面上。

你可以让 MAC 按制作需要检索和取用，也可以下载原件，在自己的动画或剪辑项目中使用。

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/branding/mac-media-assets-overview-dark.webp" />
    <source media="(prefers-color-scheme: light)" srcset="assets/branding/mac-media-assets-overview.webp" />
    <img src="assets/branding/mac-media-assets-overview.webp" alt="Med Auto Cast Assets 素材库总览" width="100%" decoding="async" loading="lazy" />
  </picture>
</p>

| 人物与动作 | 医学结构 | 日常生活 |
| :---: | :---: | :---: |
| [![年轻男性坐在扶手椅上阅读报告，双脚落地，旁边放有圆凳](payloads/paper-theatre/mac_young_man_seat_report_stand_v1/ac16dc26346a141b72a7/samples/keyframes/15.webp)](payloads/paper-theatre/mac_young_man_seat_report_stand_v1/ac16dc26346a141b72a7/samples/sample.mp4) | [![肾脏冠状切面的结构总览与局部说明](payloads/paper-theatre/mac_kidney_structure_reveal_v1/87e27d778734f4cecfd9/samples/complete-background-light.webp)](payloads/paper-theatre/mac_kidney_structure_reveal_v1/87e27d778734f4cecfd9/samples/sample.mp4) | [![切配、入锅和翻炒的独立纸件与动作](payloads/paper-theatre/mac_cooking_action_v1/42d682eb6e16a5bcf8e4/samples/keyframes/14.webp)](payloads/paper-theatre/mac_cooking_action_v1/42d682eb6e16a5bcf8e4/samples/sample.mp4) |
| 落座、取报告与起身 | 从总览到逐层解释 | 从备餐到翻炒、盛盘 |

点击预览图打开对应的 MP4 样片。

[覆盖与复用范围](docs/asset-coverage.md) · [了解动作包](docs/asset-coverage.md) · [开始使用](#开始使用)

## 这里有什么

公开库按 `collections/taxonomy.json` 组织可检索条目，同一素材的历史版本不重复计数，精确条目与实时数量以 `python3 tools/query_assets.py` 为准；一个部件包可以包含多张原图。

| 类别 | 可以用来做什么 |
| --- | --- |
| 人物与姿态 | 选择成人、儿童、老人、孕妇和通用医生角色，搭配站立、坐姿、伸手等姿态 |
| 医学结构 | 用总览、解释近景和简化图讲解器官与解剖关系 |
| 生理过程 | 气体交换、胰岛素信号与葡萄糖转运、负反馈关系等可编辑过程示意 |
| 病理变化 | 管腔狭窄、炎症细胞募集、肿瘤转移等病理示意 |
| 诊疗操作 | 内镜观察与靶向取样等局部操作关系 |
| 风险与决策沟通 | 相同分母的绝对风险比较、筛查结果四格关系 |
| 动作与代码组件 | 制作行走、坐站、轻扶照护、家庭监测，以及结构揭示与开合动画 |
| 环境与舞台 | 搭建诊室、候诊区、居家和厨房场景，组合门窗、桌椅与床 |
| 饮食与生活方式 | 呈现餐盘搭配、备餐、切配与烹饪 |
| 检查与家庭监测 | 组合血糖仪、试纸、血压主机、袖带、探头和标本管 |
| 资料与时间 | 用报告、记录本、台历、信封和纸页串起检查与随访 |
| 纸材与固定件 | 加入纸纹、描图纸、胶带、夹子、图钉和印章 |
| 治疗与照护 | 呈现药瓶、包装、吸入器与敷料 |
| 配乐 | 选择情绪配乐、分轨和可编辑 MIDI，配合旁白调整节奏 |
| 事件拟音 | 为纸件接触、脚步、落座、衣料、器械和烹饪动作配声 |

## 从素材到镜头

**按想表达的内容找素材。** 可以搜索中文名称、同义词、角色、姿态或动作。例如，讲家庭血压监测时，寻找袖带、主机与佩戴动作；解释肾脏时，先看结构总览，再选择适合近景讲解的分层素材。

**从组合开始，也能逐件调整。** `collections/assemblies.json` 与 `collections/event-kits.json` 提供装配与事件组合，涵盖报告交接、随访记录、家庭监测和备餐等情境。动作包附带可编辑代码、原件和样片；部件如何拆分、怎样连接，见各包说明。你可以按自己的故事调整构图、比例、时长和声音。

**先看原件，再放进作品。** 预览帮助你判断风格与表达是否合适；取用时保留来源和版本，并在当前镜头中复核人物比例、接触关系、动作、听感和医学表达。没有合适素材时，可以适配或新创。

医学素材还可按医学系统、患者任务、主题与人群组合检索；可编辑代码组件提供独立代码与交互预览，医学和当前镜头审核保持待审。[查看医学过程组件](collections/rigs.json)与[20类科普任务的覆盖及缺口](collections/medical-coverage.json)。

源码默认构建轻量目录包，选中素材时再按精确版本获取媒体，并共享缓存；完整源码库保留原始字节。详见[轻量安装与离线使用](docs/media-storage.md)。

## 开始使用

### 随 Med Auto Cast 使用

通过 OPL 安装 MAC 时，会一并安装本库：

```bash
opl pack install med-autocast --json
```

安装后，在新的 MAC 任务中说明主题、受众和制作目录，例如：

> “为刚开始居家测血压的患者制作一段科普动画。先在素材库里查找血压计、袖带和佩戴动作，给我看合适的素材，再设计分镜。”

MAC 会按项目需要检索和取用素材。完整制作流程见 [Med Auto Cast](https://github.com/gaofeng21cn/med-autocast#安装与开始使用)。

### 独立浏览与下载

也可以直接通过实时查询或本地预览页面查看原件位置、来源与使用范围（参考[覆盖与复用范围](docs/asset-coverage.md)）。下载全库后，查询和预览可离线进行；需要 Git、Python 3.11 或更新版本，以及现代浏览器。

```bash
git clone --depth 1 https://github.com/gaofeng21cn/med-autocast-assets.git
cd med-autocast-assets
python3 tools/query_assets.py --query 肾脏 --limit 5
python3 tools/query_assets.py --character-role 老年男性 --pose seated --limit 5
python3 tools/query_assets.py --system 呼吸 --patient-task 理解身体功能
```

JSON 查询结果中的 `selection` 保留精确素材 ID、revision、record_ref 和记录哈希；
`selection.app_handoff` 可直接作为 `open_opl_apps` 的输入，打开同一素材的共享审看页。
该页由素材库读取已安装包内的精确记录，重新核对身份、哈希与当前策展状态；无需手工寻找记录路径。
没有图形宿主时，用 `python3 tools/query_assets.py --app-review` 从标准输入传入
`{"asset_id":"精确ID","revision":"对应版本"}`，读取相同结果。
旧的工作区 `asset_record_path` 输入仍可用，读取范围保持在已登记工作区内。

加上 `--json` 可查看原件相对路径、来源记录和完整字段。图片、声音与动作源码位于 `payloads/`。

要播放动作、拖动时间轴或试听声音，在仓库根目录启动本地预览：

```bash
python3 -m http.server 8000 --bind 127.0.0.1
```

然后打开[动作样片](http://127.0.0.1:8000/tools/preview-engine/motion.html)、[装配预览](http://127.0.0.1:8000/tools/preview-engine/index.html)或[配乐与拟音](http://127.0.0.1:8000/tools/preview-engine/audio.html)。

## 进一步了解

- [文档索引](docs/README.md)：完整文档导航与日常维护验证入口。
- [动作包说明](docs/asset-coverage.md)：选择人物、医学结构和生活动作，了解取用方式与适用范围。
- [覆盖与组合](docs/asset-coverage.md)：查看角色姿态、可重组组合和现有缺口。
- [轻量安装与媒体缓存](docs/media-storage.md)：按需获取、主题预取、离线使用与体积管理。
- [治理、初稿准备与审看](docs/governance-and-review.md)：检索、实看、代表镜头试装与审看分层边界。
- [维护与贡献](docs/README.md#维护验证)：目录结构、素材登记、校验与发布入口。

## 许可与来源

原创工具代码和文档采用 [Apache-2.0](LICENSE)。媒体原件及第三方内容按各自记录的授权、署名和复用范围使用，取用前请查看对应来源记录；仓库代码许可证不改变媒体授权，详见 [NOTICE](NOTICE)。

公共库提供通用素材。作者专属形象、授权声线、私人品牌包和带品牌样片由各自的私有作者档案保管。素材的审看范围见[治理与审看说明](docs/governance-and-review.md)。
