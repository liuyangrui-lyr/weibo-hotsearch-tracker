# scripts 目录说明

本目录按用途分为四组；目录结构见项目根目录 `README.md` 第七节。

## 一、采集与登录

| 脚本 | 用途 |
|---|---|
| `multi_board_tracker.py` | **核心**：六榜定时采样主体，`--tick` 跑一轮，需外部循环调度 |
| `event_crawler.py` | 底层 HTTP 封装：榜单、正文、评论、配图抓取 |
| `safety.py` | 安全护栏：限速、熔断、审计（风控判据唯一出处） |
| `watchdog.py` | 自愈守护：异常自动重启 |
| `selftest_guardrails.py` | 护栏离线自检（假 HTTP 响应，不联网） |
| `grab_browser_cookie.py` | 从已登录浏览器获取 Cookie 写入 `config/cookie.txt` |
| `login_then_crawl.py` | 一条龙：开浏览器 → 登录 → 导 Cookie → 采集 |
| `decrypt_profile_cookies.py` | 从浏览器 profile 解密 Cookie（旧版浏览器有效；v20 加密已不可用） |
| `probe_weibo.py` | 连通性体检（只发 2 次请求） |
| `probe_bands.py` | 分类榜接口 / 评论游标探测 |

## 二、导出与报告

| 脚本 | 用途 |
|---|---|
| `export_boards.py` | 导出事件表、热度明细、事件评论信息及三张统计图 |
| `export_heat_matrix.py` | 导出热度变化表（话题 × 采样时刻） |
| `export_timeline.py` | 导出采样时间表 |
| `fill_pic_column.py` | 离线回填事件表的「图片」列（**必须最后跑**） |
| `fetch_boards_pics.py` | 下载话题配图到 `事件图/`，并回写图片列 |
| `gen_boards_report.py` | 生成分析报告 + 热度衰减曲线 |
| `gen_report_html.py` | 报告 Markdown → 规范 HTML |

正确的导出顺序：

```bash
python scripts/export_boards.py
python scripts/export_heat_matrix.py
python scripts/export_timeline.py
python scripts/fill_pic_column.py   # 最后执行，避免被前面的导出覆盖
```

## 三、多人合并与补采

| 脚本 | 用途 |
|---|---|
| `merge_teams.py` | 合并多名成员的 `multi_boards.db`：对齐榜单编号、重算 `topic_id`、按主键去重 |
| `backfill_posts_html.py` | **实际有效**的正文/配图补采：解析 `s.weibo.com/weibo?q=` 搜索页 HTML |
| `backfill_posts.py` | 早期 JSON API 补采版（搜索接口被登录墙拦截后已弃用，仅留存） |

多人合并用法（把所有成员的 `multi_boards.db` 放进一个干净目录，再运行）：

```bash
python scripts/merge_teams.py <成员db所在目录> 合并库.db
```

合并后图片因事件表序号重排需要按「旧序号 → 新序号」映射重命名，命名统一为 `新序号-k.jpg`，
与 `fill_pic_column.py` 的 `P{序号}` 引用一一对应。

## 四、早期单榜模式与历史维护

- `hot_tracker.py`、`export_tracker.py`、`gen_report.py`：早期总榜生命周期追踪模式（单榜单 / 每小时）。
- `probe_ui.py`：早期用真实浏览器排查接口的一次性工具。
- `maintenance/`：采集过程中针对本地数据的**一次性维护脚本**（图片转正、重编号、预下载配图等），
  详见 [maintenance/README.md](maintenance/README.md)。日常使用不需要运行。
