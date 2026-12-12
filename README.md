# 群聊使用排行榜

AstrBot 插件。分别统计每个群聊的 CCB 和 GBP 指令使用量，按次数降序生成带头像、群名、群号和次数的前 12 名图片。

| 指令 | 说明 |
| --- | --- |
| `-ccb排行 [时段]` | CCB 跨群榜。别名 `-ccbrank` |
| `-gbp排行 [时段]` | GBP 跨群榜。别名 `-gbprank` |

时段可填 `五分钟`、`十分钟`、`一小时`、`半天`、`一天`，或 `5m`、`10m`、`1h`、`12h`、`24h`。省略时段时查询最近一天。示例中的 `-` 是 AstrBot 唤醒前缀。

从启用插件时开始统计。群里每条实际进入目标插件处理的指令计一次，含目标插件自己的查询指令和触发冷却的操作。数据只保存近一天的群资料和按秒汇总的次数，过期数据会定期清理。

## 隐私与群资料

- `excluded_groups` 填群号或群 OpenID。黑名单群在加载配置时清除已有统计，后续也不记录和展示。
- 跨群查询默认仅限 AstrBot 管理员。需要公开榜单时，可打开 `allow_public_queries`。
- OneBot 按 QQ 群号显示群头像。QQ 官方普通群聊只提供群 OpenID，头像不可用时用占位图。可在 `qq_group_numbers` 加入 `群OpenID=QQ群号`，用于显示实际群号和头像。群名以适配器返回的资料为准。

## 安装

在 AstrBot 插件管理中从仓库安装，填写 `https://github.com/block-fox/astrbot_plugin_group_activity`。支持 AstrBot 4.30.4，使用其自带的 Pillow 和 aiohttp。Linux 可安装 `fonts-noto-cjk`，也可在 `font_path` 指定中文字体文件。
