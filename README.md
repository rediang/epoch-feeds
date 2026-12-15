# epoch-feeds

纪元自建 RSS：GitHub Actions 每小时抓取上游源，清洗后发布到 GitHub Pages。

> 2026-12-15：已清空全部旧源（新闻 RSS 与 YouTube 镜像），准备改为 Telegram 频道源（RSSHub 路由 `rsshub:/telegram/channel/频道名`）。

也镜像部分 YouTube 频道官方 Atom 源（`youtube.json`），写入 `feeds/yt-<channel_id>.xml`，保留原始 `yt:videoId` / `media:*` 字段；抓取失败时保留上次成功的文件。

## 用法

启用 Pages（Settings → Pages → Source: GitHub Actions）后，地址形如：

`https://rediang.github.io/epoch-feeds/feeds/zaobao.xml`

**RSSHub 源**：`feeds.json` 里写 `"url": "rsshub:/路由"`（如 `rsshub:/nytimes`），workflow 会临时启动一个 RSSHub 容器去抓取。路由见 https://docs.rsshub.app/routes/

YouTube 镜像示例：

`https://rediang.github.io/epoch-feeds/feeds/yt-UCRtmhO2ahi0rDcRadfeNtFQ.xml`

把该 URL 填进 eponews「纪元RSS」订阅源。

手动触发：Actions → Build RSS feeds → Run workflow。

## 费用

0（GitHub 免费额度内）。

## Telegram 频道转发

`forward.json` 里配置要转发的频道：GitHub Actions 每 15 分钟用 RSSHub 抓取源频道（`/telegram/channel/频道名`），把新帖原文（文字、格式、图片、视频）用你的机器人发到目标频道，并把源频道的尾巴替换成 `footer`。

- 机器人令牌：仓库 Settings → Secrets and variables → Actions → New repository secret，名称 `TELEGRAM_BOT_TOKEN`。没填就跳过转发。
- 机器人必须是目标频道的管理员（有"发布消息"权限）。
- 每个源第一次运行时只记录进度、不发帖，之后只转发新帖。进度保存在 Actions 缓存里（`tg_state.json`）。
- 会员自定义动态表情会以对应的普通表情发出（Telegram 不允许普通机器人发自定义表情）。

新增一个源，往 `forward.json` 加一项：

```json
{"source": "频道名", "target": "@aw288", "footer_regex": "源频道尾巴的正则", "footer": "📣频道:@AW288 投稿:@XG1100"}
```
