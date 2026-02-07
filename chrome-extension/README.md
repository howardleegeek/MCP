# 🦞 Twitter Poster Chrome Extension

一键发推的 Chrome 扩展，支持 RapidAPI 和 Browser 模式。

## 📦 包含文件

```
chrome-extension/
├── manifest.json          # 扩展配置
├── popup/
│   ├── popup.html        # 弹出窗口 UI
│   ├── popup.css         # 样式
│   └── popup.js          # 交互逻辑
├── content/
│   └── content.js        # 页面脚本（在 Twitter 页面运行）
├── background/
│   └── background.js     # 后台服务
└── icons/
    ├── icon16.svg        # 图标（需要转 PNG）
    ├── icon48.svg
    └── icon128.svg
```

## 🚀 安装方法

### 方法 1: 开发者模式加载（推荐测试）

1. 打开 Chrome，访问 `chrome://extensions/`
2. 开启右上角的 **"开发者模式"**
3. 点击 **"加载已解压的扩展程序"**
4. 选择 `chrome-extension` 文件夹
5. 扩展已安装！🎉

### 方法 2: 打包安装

```bash
# 1. 将 SVG 图标转为 PNG
# 可以使用在线工具: https://convertio.co/svg-png/

# 2. 修改 manifest.json 中的图标路径
# 将 .svg 改为 .png

# 3. 在 Chrome 扩展页面点击 "打包扩展程序"
# 选择 chrome-extension 文件夹
# 生成 .crx 和 .pem 文件

# 4. 将 .crx 文件拖入 Chrome 扩展页面
```

### 方法 3: Chrome Web Store（发布）

```bash
# 1. 准备材料
# - 图标 PNG 文件 (128x128, 48x48, 16x16)
# - 截图 (1280x800 或 640x400)
# - 描述文字

# 2. 打包
# zip -r twitter-poster.zip chrome-extension/

# 3. 上传
# https://chrome.google.com/webstore/devconsole
# 支付 $5 注册费
# 上传 zip 文件
```

## 🎯 功能

### 1. 快速发推
- 点击扩展图标，输入内容，一键发布
- 字符计数，超过 280 警告
- 支持添加表情和话题标签

### 2. 推文串 (Thread)
- 多行输入，自动分割成多条推文
- 可设置发布间隔
- 自动回复链

### 3. 两种发帖模式

**RapidAPI 模式（推荐）**
- ✅ 不会被 Twitter 检测
- ✅ 不需要打开 Twitter 页面
- ⚠️ 需要 API Key
- ⚠️ 免费额度有限

**Browser 模式**
- ✅ 免费，无限制
- ✅ 在当前页面直接操作
- ⚠️ 需要打开 Twitter 页面
- ⚠️ 有被封号风险

### 4. 右键菜单
- 选中文字 → 右键 → "发推选中内容"
- 任意页面 → 右键 → "发推当前链接"

### 5. 统计功能
- 今日发帖数
- 总计发帖数
- 上次发帖时间

## ⚙️ 配置

### 1. 获取 RapidAPI Key

1. 访问 https://rapidapi.com
2. 搜索 "Twitter API" 或 "Twitter API 45"
3. 点击 "Subscribe to Test"
4. 选择免费套餐 (Free)
5. 复制 `X-RapidAPI-Key`

### 2. 配置扩展

1. 点击扩展图标
2. 切换到 "配置" 标签
3. 粘贴 RapidAPI Key
4. 点击 "保存配置"

### 3. 测试

1. 切换到 "发推" 标签
2. 选择 "RapidAPI" 模式
3. 输入测试内容
4. 点击 "发布推文"

## ⌨️ 快捷键

- `Ctrl/Cmd + Shift + T` - 打开扩展弹窗

## 🔒 隐私说明

- API Key 存储在浏览器本地，不会上传到任何服务器
- 发帖历史只保存在本地
- 不会收集任何用户数据

## 🐛 故障排除

### 扩展不显示
- 检查是否开启了开发者模式
- 重新加载扩展

### RapidAPI 报错
- 检查 API Key 是否正确
- 检查是否超出免费额度
- 查看 RapidAPI Dashboard 使用情况

### Browser 模式无法发推
- 确保已登录 Twitter
- 确保当前页面是 twitter.com
- 等待页面完全加载

### 图标显示异常
- 需要将 SVG 转换为 PNG
- 使用在线转换工具

## 📝 更新日志

### v1.0.0
- ✅ 基础发推功能
- ✅ RapidAPI 支持
- ✅ Browser 模式
- ✅ 推文串功能
- ✅ 右键菜单
- ✅ 使用统计

## 🛠️ 开发

```bash
# 修改代码后刷新扩展
chrome://extensions/ → 点击刷新按钮

# 查看日志
chrome://extensions/ → 点击"背景页"链接
F12 打开开发者工具
```

## 📚 相关链接

- [RapidAPI](https://rapidapi.com)
- [Chrome Extension 文档](https://developer.chrome.com/docs/extensions/)
- [Manifest V3 文档](https://developer.chrome.com/docs/extensions/mv3/intro/)

---

**Built with 🦞 by ClawGlasses**
