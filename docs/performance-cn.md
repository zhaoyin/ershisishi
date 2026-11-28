# 国内网络实测与分发策略（2026-11-28）

## 实测（本机，直连 GitHub Release）

| 操作 | 数据量 | 耗时 | 平均速度 |
|---|---|---|---|
| bootstrap 下载 catalog.db.xz | 3.5 MB | 34 s | **103 KB/s** |
| 首问「项羽」：路由到史记/汉书/后汉书 | 63 MB（3 本） | 146 s | **~430 KB/s**（并发前单流约 100–150 KB/s） |
| 首问「李自成」（accept 脚本，含 2 本书） | 68 MB | 62 s | ~1.1 MB/s（波动） |
| 二问「苏轼」（另下宋史） | 15 MB | 81 s | ~190 KB/s |

结论：**功能全部通过，但 GitHub 直连在国内速度 100–400 KB/s，首问 1–3 分钟，不适合作为国内主源。**

## 分发策略（按优先级）

1. **腾讯 COS / 阿里 OSS + CDN（国内主源，需账号）**
   上传 `dist/release/assets/` 到 `/{build}/`，`sources.json` 的 mirrors 加：
   `https://<bucket>.cos.<region>.myqcloud.com/{build}/{asset}`
   成本约每月几元；国内可达 10–30 MB/s，首问降到 2–5 秒。
2. **Gitee Release（国内备用，需账号）**
   单附件 ≤100 MB；本项目单资产最大 4.7 MB，全部合规。
   命令：`GITEE_TOKEN=... python3 tools/publish.py --owner <你> --repo ershisishi --tag v1.2.0 --execute --gitee`
3. **jsDelivr（无需新账号，但要把资产放进仓库内容）**
   单文件 ≤20 MB；本库资产全部合规。做法：把 `dist/release/assets/` 提交到仓库 `assets/` 并打 tag
   `data-v1.2.0`，镜像 base 写 `https://cdn.jsdelivr.net/gh/zhaoyin/ershisishi@data-v1.2.0/assets/{asset}`。
   代价是仓库 +124 MB、推送慢，且 jsDelivr 国内速度不稳定（实测小文件 TTFB 1.8 s）。
4. **海外用户**：GitHub 直连即可，实测海外 CI 与云端访问正常。

## bootstrap 的多源行为

`sources.json.mirrors` 里所有源并发探测（Range 256 KB，2.5 s 超时，低于 50 KB/s 判不可用），
按吞吐选最快；单本下载失败自动换源。加一个国内源后，国内自动走国内、海外自动走 GitHub，无需 IP 判断。

## 完成国内加速所需

- 方式 A（推荐）：提供 COS/OSS 的 bucket + 临时密钥（或本机 `coscmd` 配置），我把 28 个资产上传并做公网 sha256 校验。
- 方式 B：提供 Gitee 仓库 + 私人令牌（写 `~/.config/ershisishi/gitee.token`，chmod 600），我执行 `publish.py --execute --gitee` 并验证。
- 方式 C：授权我把 `assets/` 提交进仓库（+124 MB）并启用 jsDelivr 镜像，我再跑一次真实验收对比速度。


## Gitee 镜像实测（2026-11-28 23:5x，已修复镜像可见性）

| 操作 | 数据量 | 耗时 | 说明 |
|---|---|---|---|
| Gitee catalog 直下 | 3.7 MB | 2.3 s | 1.6 MB/s（对比 GitHub 103 KB/s） |
| 包内 bootstrap 竞速 | — | 6.3 s | 自动选 gitee（探测 792 KB/s），catalog 装好 |
| 首问「李自成」（早停后只下 1 本） | 35.5 MB | 5.7 s | 命中《明史·卷三百九》 |
| 二问「苏轼」 | 15.4 MB | 6.2 s | 命中《宋史·卷三百三十八》 |
| 包内 bootstrap 后首查「苏轼」 | 15.4 MB | 9.4 s | gitee 源，含下载与建连接 |

结论：Gitee 作为国内主源可用，首问 6–10 秒；后续同书查询毫秒级。
