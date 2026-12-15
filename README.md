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

已改到 Mac 上运行（rsshub 文件夹里的 `tg-forwarder` 容器，每 5 分钟检查一次），因为 GitHub 免费版的定时任务实际每天只跑 1–2 次，不适合实时转发。
