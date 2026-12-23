# GitHub 明星榜（独立部署版）

每小时自动更新的 GitHub 明星榜静态站：日榜 / 🌱 新星潜力 / 周榜 / 月榜 / 热门 Skill 五榜，
中文界面，含语言筛选、搜索、结构化简介，Skill 条目带安装方式（摘自仓库 README）与一键复制。
页面自包含（内嵌 CSS/JS，无外部 CDN），国内打开快。

## 本地生成

```bash
python3 generate.py   # 仅用标准库，Python 3.9+
```

产物：`data.json`（原始数据）+ `index.html`（可直接打开或部署的单文件页面）。

数据来源：`github.com/trending?since=daily|weekly|monthly` 页面解析；
新星潜力榜用 GitHub Search API 只收 30 天内新建仓库，并按年龄设星数上限
（7 天 ≤2500、14 天 ≤5000、30 天 ≤8000）避免已爆仓库占榜，按日均涨星速度、
Fork 率、更新活跃度与资料完整度打潜力分，过滤刷星农场（星数雷同的批量新仓）、
纯清单/Skill 集合与 Fork 率异常过高者；潜力分是发现信号，不是质量保证。
热门 Skill 用 GitHub Search API（免 token，限流时自动降级为 Trending 中的 skill 仓库）；
安装命令从 `raw.githubusercontent.com` 抓 README 提取，提取不到的条目标注「看仓库说明」，不编造。

## 部署到 Cloudflare Pages（推荐，国内访问相对友好）

1. 把本目录推到一个 GitHub 仓库。
2. Cloudflare 控制台 → Workers & Pages → Create → Pages → Connect to Git，选该仓库。
3. 构建设置：Framework preset 选 None，Build command 留空（或 `python3 generate.py`），
   Build output directory 填 `/`（根目录，index.html 在根目录）。
4. Deploy 后得到 `*.pages.dev` 域名即可访问；之后每次 push 自动重新部署。

## 部署到 GitHub Pages

1. 把本目录推到 GitHub 仓库（如 `github-stars`）。
2. 仓库 Settings → Pages → Source 选 `Deploy from a branch`，分支 `main`、目录 `/ (root)`。
3. 几分钟后访问 `https://<用户名>.github.io/<仓库名>/`。
   注意：github.io 在国内有时较慢，可再套 Cloudflare 代理或换 Cloudflare Pages。

## 每天自动更新（GitHub Actions）

仓库已带 `.github/workflows/update.yml`：每小时第 17 分钟
自动跑 `generate.py` 并把新的 `index.html` / `data.json` / `summaries.json` 提交回仓库，
Cloudflare Pages / GitHub Pages 随之自动重新部署。也可以在 Actions 页手动触发（workflow_dispatch）。

前置条件：仓库 Settings → Actions → General → Workflow permissions 选
`Read and write permissions`（workflow 里已声明 `contents: write`）。

## 绑定自有域名

- **Cloudflare Pages**：项目 → Custom domains → Set up a custom domain，
  按提示在域名 DNS 加一条 CNAME 指向 `*.pages.dev`，HTTPS 证书自动签发。
- **GitHub Pages**：Settings → Pages → Custom domain 填域名，
  DNS 加 CNAME 指向 `<用户名>.github.io`（子域名）或 A 记录（根域名，指向 GitHub Pages 的四个 IP），
  勾选 Enforce HTTPS。
- 域名需先在注册商购买；若用国内云厂商托管并绑自有域名，通常需要 ICP 备案，
  Cloudflare Pages / GitHub Pages 这类境外托管不需要备案，但访问速度视线路而定。

## 变现占位

页面顶部有赞助位占位、底部有邮箱订阅占位（演示用）。接真实赞助/订阅时，
把占位换成赞助商链接和订阅服务（如 Buttondown / Mailchimp）的表单即可。
