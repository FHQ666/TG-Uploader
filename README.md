# TG Uploader 4.0

在 [Releases](https://github.com/FHQ666/TG-Uploader/releases) 选择 Windows 桌面上传工具或 Linux amd64 NAS 镜像。两者独立运行。首次连接需使用自己的 Telegram API ID 和 API Hash。仅处理有权访问和备份的文件。

## Windows 桌面版

将 EXE 放在独立可写文件夹，双击运行。登录和队列存放在旁边的 private 目录。不要分享该目录或让多个程序共用同一登录文件。源码运行可在 desktop 目录执行 setup.cmd 后打开 queue.cmd。建议 Python 3.13 x64。

## Docker 网页版

支持上传、下载、目录监控。导入镜像后映射 TCP 8686，设置 ADMIN_PASSWORD 为至少 12 位的独立密码，仅在可信网络访问。将专用数据目录挂到 /data（读写），上传源挂到 /media（只读），下载目录挂到 /downloads（读写）。多盘可分别挂在 /media/A、/media/B 和 /downloads/A、/downloads/B。给运行用户分配相应权限，默认 UID/GID 为 10001。重建容器前备份 /data。

也可进入 docker 目录，复制 .env.example 为 .env，填写密码、已有目录的绝对路径及 UID/GID。默认仅监听本机。可选填 TG_SOCKS_HOST（IPv4）与 TG_SOCKS_PORT，再在网页设置启用。默认使用系统网络。

```sh
docker load -i TG-Uploader-linux-amd64.tar
docker compose up -d --no-build
```

若自行构建，执行 docker compose up -d --build。

## 上传命名

每个目录可独立开启上传后缀和文件名清理，均默认关闭。清理可逐行删除文字、去链接与账号、只保留开头或括号序号。先预览再入队。同名冲突会提示调整。说明可选追加清理后的文件名，跳过 video 开头。源文件保持不变。宽松查重依据文件名与大小，可能误判。
