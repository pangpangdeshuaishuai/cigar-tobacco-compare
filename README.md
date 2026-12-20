# cigar-tobacco-compare

雪茄 / 斗草海淘比价数据快照。GitHub Actions 每 30 分钟抓取一次，写入 `data/`：

- `data/cigar.json`：70站、CP站（单支清仓区）、COH港站 全目录快照
- `data/tobacco.json`：70站、生活站、DP站 斗草全目录快照

豆包工作台「茄草比价工作台」通过 `https://fastly.jsdelivr.net/gh/pangpangdeshuaishuai/cigar-tobacco-compare@main/data/*.json` 读取。

价格来自各站公开页面，仅供比价参考，不含运费、税费，以各站下单页结算为准。
