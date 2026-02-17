# X Pro (TweetDeck) Notes (2026-02)

目标: 我先把 X Pro 的核心概念/功能、营销团队的常用工作流、以及后续我们做“营销工程软件”的功能映射整理下来，方便直接拆需求。

参考: X Help Center (X Pro / advanced features / teams / delegate)。

## 1. X Pro 是什么

X Pro 是 X 的多列仪表盘产品（原 TweetDeck），入口在 `https://pro.x.com/`。它适合同时看多个时间线/搜索/通知列，并在同一个界面完成发帖、回复、收藏、排程等操作。

关键限制:

- 不是移动端产品: 视口宽高都要大于 500px 才能使用新版本。
- 支持多账号: 可以在同一个 X Pro 登录态下切换/连接多个账号。
- 团队协作优先走 Delegate/Teams（不建议共享主号密码）。

## 2. 核心概念

### 2.1 Columns（列）

X Pro 的基本单位。可以“并排看”不同信息流。

常见列类型（Help Center 列出来的）:

- Home: 某个账号的 Home timeline
- Notifications: 某个账号的通知（被转推/点赞/提及/被关注等）
- Search: 某个搜索 query
- Lists: 某个 List
- Communities: 你加入的社区
- Explore: Explore/trending
- Bookmarked posts: 书签流
- Profiles: 某个账号的 profile 流
- Messages (one account): 某个账号的 DM
- Scheduled: 你排程的 posts

常用操作:

- Add column: 导航栏点 “Add column”（快捷键 `A`）
- Delete column: 列头部 filter 图标 → Delete column
- Reorder columns: 列顶部 “6-dot” 拖拽，或左侧导航图标拖拽

### 2.2 Decks（工作区）

Decks 是把多列“分组”的工作区概念，用来把不同场景（品牌监控/竞品监控/增长/客服等）分开。

### 2.3 Collections（集合）

可把 posts 按主题/事件组织起来，作为列展示，也可以分享 URL（公共可见）。

### 2.4 Scheduling（排程）

X Pro 支持排程发帖；排程列表可以用 Scheduled 列查看/编辑。注意: X Pro 不支持排程 DM。

### 2.5 Filters / Advanced Search（过滤/高级搜索）

列头的 filter 可按关键词、媒体类型、日期/时间、语言、包含/排除 repost 等筛选；也支持按最小转推/点赞/回复数过滤，以及通知/声音提醒。

## 3. 团队协作: Delegate / Teams（重点给营销团队）

### 3.1 Delegate（推荐）

Delegate 的定位是“多人协作管理同一个账号，不共享密码”。Delegate 在 X.com 与 X Pro 都可用，但**开启/邀请**需要在 X.com 完成。

角色与权限（Help Center 摘要）:

- Owner: 管密码/手机号/登录验证；可邀请 admin/contributor；可代账号执行发帖/转推/DM/点赞等；可排程、删帖、建 lists
- Admin: 可邀请；可代账号执行动作；可排程、删帖、建 lists/collections；可看 post analytics
- Contributor: 可代账号执行动作；可排程、删帖、建 lists/collections；不能管理团队

开启与邀请（Owner 在 X.com）:

1. X.com 登录要共享权限的账号（Owner）
2. Your account → Security and account access → X Delegate → Invite a member
3. 输入对方 @username，选择 admin 或 contributor，发送邀请
4. 对方在 `Delegate` 页面接受后即可在 X Pro 里“切换到被委托账号”操作

### 3.2 Teams（历史/兼容）

X Pro 也有 Teams（与 Delegate 类似的目标），Owner/Admin/Contributor 三种角色。文档仍在，但 X 的产品路线看起来更偏 Delegate（团队协作建议按 Delegate 设计）。

## 4. 营销团队推荐的 X Pro Deck 模板

### 4.1 Brand Ops（品牌运营）

- Notifications（@ClawGlasses）
- Mentions Search: `@ClawGlasses OR ClawGlasses OR clawglasses.com`
- Scheduled（排程队列）
- Bookmarks（待二次创作/引用的素材）

### 4.2 Market Intel（竞品与行业）

- Search: `("AI glasses" OR "smart glasses") (launch OR demo OR shipping)`
- Search: 竞品品牌名 + `filter:media`
- Lists: influencers / builders / journalists（按 list 分列）
- Explore（趋势）

### 4.3 Community / Support（社区与客服）

- Search: `@ClawGlasses (help OR issue OR problem OR bug OR shipping)`
- Search: `ClawGlasses (refund OR broken OR not working)`（可配语言过滤）
- Profiles: 高频互动用户/关键 KOL

## 5. 给“营销工程软件”的功能映射（我们要做的产品）

X Pro 是“操作台”；我们要做的工程软件更像“工作流系统 + 数据层 + 自动化层”，把以下能力产品化:

### 5.1 必做（MVP）

- 账号与权限: 以 Delegate 为主，不存主号密码；支持多品牌号
- 内容日历: 选账号 → 发帖/线程 → 定时（内部 scheduler）→ 发布记录
- 监控与收件箱: mentions/关键词/竞品搜索 → 归档/分派/标注优先级
- 智能回复草稿: 生成 1-3 句“有信息量”的 reply（可配置语气/人设），但按团队权限决定是否自动发
- 安全护栏: 发帖前强校验“当前身份/委托身份”，避免发错号；失败自动截图 + 记录 DOM/HTML

### 5.2 增强（Phase 2）

- 统一素材库: 图片/视频/短链/UTM 模板
- A/B 模板与变体: 同主题不同表达，避免重复
- KPI 看板: 发帖、互动、点击、转化（外部数据源）

### 5.3 与 X API 的关系

- “发布/拉数据”尽量走官方 X API（你准备买 credit）
- X Pro 的“多列 UI/Teams/Delegate 管理”属于产品功能层，官方不一定给同等 API 能力；工程上应做好“API 能做的做 API，做不了的用人/流程或保留 X Pro 作为操作台”。

## 6. 下一步（我建议）

1. 我可以按你们营销团队角色（运营/增长/客服/内容）做一份“Deck 模板 + 搜索 query 模板”列表，直接复制即可用。
2. 等你买好 X API credit 后，我会把你们要的工程软件拆成一个清晰的 backlog（数据、权限、发布、监控、LLM、审计），并落到一个 Next.js + API service 的 repo 结构里。

## References（官方帮助中心）

- About X Pro: https://help.x.com/en/using-x/about-x-pro
- Advanced X Pro features: https://help.x.com/en/using-x/x-pro
- How to use X Pro: https://help.x.com/en/using-x/how-to-use-x-pro
- Delegate: https://help.x.com/en/using-x/x-delegate
