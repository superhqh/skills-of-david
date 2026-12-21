# skills-of-david

David 的 Codex 技能合集。点击技能名称查看完整说明，展开下方的安装与使用示例即可复制命令。

## 技能列表

- [**豆瓣电影筛选**](skills/douban-movie-filter/SKILL.md)（`douban-movie-filter`）按评分、评价人数、年份、地区和类型筛选电影，可排除已看影片，生成带豆瓣链接的片单。

  <details>
  <summary>安装与使用示例 · Python 3.10+</summary>

  ### 安装

  在 Codex 对话框中发送以下内容。

  ```text
  $skill-installer 请从 https://github.com/superhqh/skills-of-david/tree/main/skills/douban-movie-filter 安装 douban-movie-filter
  ```

  安装后打开新对话。如果找不到技能，请重启 Codex。

  ### 使用示例

  ```text
  $douban-movie-filter 找 2015 年以来豆瓣评分至少 8 分、至少 5 万人评价的悬疑电影，排除恐怖片，按评分从高到低列出前 10 部。
  ```

  ```text
  $douban-movie-filter 从我提供的 movies.json 里选出 5 部科幻片，排除 seen.csv 中看过的电影，按评价人数排序。
  ```

  ### 运行环境与数据来源

  - 基础筛选需要 Python 3.10 或更高版本，仅使用标准库。
  - 在线筛选使用第三方索引[瓣影寻踪](https://douban-scout.kfstorm.com/)，评分和评价人数可能与豆瓣实时数据有差异。离线筛选可读取该服务返回的 JSON 对象或其中的 `items` 数组。
  - 已看记录可使用本地 JSON、CSV 或逐行记录豆瓣电影 ID 的文本文件。脚本在本地排除已看条目。
  - 通过命令行查询榜单、补充详情或读取已配置账号的观影记录需要另行安装 [douban-cli](https://github.com/Marvae/douban-cli)。

  </details>
