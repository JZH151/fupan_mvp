#!/usr/bin/env bash
# 复盘盒子 - Oracle Cloud 免费 ARM 服务器一键部署脚本
# 适用：Ubuntu 22.04 / 24.04 ARM64（Oracle Always Free）
set -euo pipefail

APP_DIR="/opt/fupanbox"
REPO="https://github.com/JZH151/fupan_mvp.git"
PORT="8501"

echo "=========================================="
echo "  复盘盒子 · Oracle 服务器部署"
echo "=========================================="

# 1. 系统依赖
echo "[1/6] 安装系统依赖…"
sudo apt-get update -y
sudo apt-get install -y python3.11 python3.11-venv python3-pip git nginx curl

# 2. 拉取代码
echo "[2/6] 拉取代码…"
if [ -d "$APP_DIR/.git" ]; then
  cd "$APP_DIR" && git pull
else
  sudo git clone "$REPO" "$APP_DIR"
  cd "$APP_DIR"
fi

# 3. Python 虚拟环境
echo "[3/6] 创建虚拟环境并安装依赖…"
sudo python3.11 -m venv "$APP_DIR/.venv"
sudo "$APP_DIR/.venv/bin/pip" install --upgrade pip
sudo "$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/requirements.txt"

# 4. 环境变量（低限流配置）
echo "[4/6] 配置环境变量…"
sudo mkdir -p "$APP_DIR/data"
sudo tee "$APP_DIR/.env" > /dev/null <<EOF
FUPAN_DATA_DIR=$APP_DIR/data
FUPAN_MAX_CONCEPTS=80
FUPAN_FETCH_HIST_OHLC=0
FUPAN_HIST_SOURCE=tx
EOF

# 5. systemd 服务（开机自启）
echo "[5/6] 创建 systemd 服务…"
sudo tee /etc/systemd/system/fupanbox.service > /dev/null <<EOF
[Unit]
Description=FupanBox Streamlit App
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=$APP_DIR
EnvironmentFile=$APP_DIR/.env
ExecStart=$APP_DIR/.venv/bin/streamlit run $APP_DIR/web/app.py --server.port=$PORT --server.address=0.0.0.0 --server.headless=true --global.developmentMode=false
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable fupanbox
sudo systemctl restart fupanbox

# 6. Nginx 反向代理（80端口）
echo "[6/6] 配置 Nginx 反向代理…"
sudo tee /etc/nginx/sites-available/fupanbox > /dev/null <<EOF
server {
    listen 80;
    server_name _;
    client_max_body_size 100m;

    location /_stcore/stream {
        proxy_pass http://127.0.0.1:$PORT;
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host \$host;
        proxy_read_timeout 86400;
    }

    location / {
        proxy_pass http://127.0.0.1:$PORT;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_read_timeout 300;
    }
}
EOF

sudo ln -sf /etc/nginx/sites-available/fupanbox /etc/nginx/sites-enabled/fupanbox
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t && sudo systemctl restart nginx

echo ""
echo "=========================================="
echo "  部署完成！"
echo "  访问地址：http://$(curl -s ifconfig.me 2>/dev/null || echo '服务器公网IP')"
echo "  服务状态：sudo systemctl status fupanbox"
echo "  查看日志：sudo journalctl -u fupanbox -f"
echo "=========================================="
