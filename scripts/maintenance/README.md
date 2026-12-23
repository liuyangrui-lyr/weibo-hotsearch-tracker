# maintenance 目录说明

采集过程中为解决**特定一次性的本地数据问题**而写的维护脚本，保留作记录与回溯，
日常采集/导出/合并均不需要运行。所有脚本均以项目根目录为基准定位 `data/` 与 `dataset_boards/`，
默认只做移动/重命名、不删除文件；运行前请先备份数据库与事件表。

| 脚本 | 用途 |
|---|---|
| `fix_imgs.py` | `.tmp` 转正、重名冲突换号、无效序号隔离（幂等，不删文件） |
| `fetch_new_pics.py` | 给尚未进入事件表序号体系的新话题预下载配图，临时命名 `T{topic_id}-{k}.jpg` |
| `merge_timgs.py` | 把 `T{topic_id}-{k}.jpg` 按新事件表并入正式图库 `新序号-k.jpg`，冲突时 k 顺延 |
| `renumber_imgs.py` | 重导事件表后，两阶段把事件图从旧序号改名到新序号 |
| `cdp_cookie.py` | 通过 CDP 从运行中的浏览器取 Cookie（浏览器自行解密，尝试绕过 v20 App-Bound 加密；需浏览器以 `--remote-debugging-port=9222` 启动） |
