# 复盘盒子 · Oracle Cloud 免费服务器部署指南

本指南帮你把复盘盒子部署到 **Oracle Cloud Always Free（永久免费）ARM 服务器**，实现：
- 电脑完全不用开，手机 24 小时随时访问
- 页面完全由我们控制，没有 Streamlit Cloud 的顶部工具栏和品牌条
- 国内访问速度比 Streamlit Cloud 快

---

## 一、申请 Oracle 免费服务器

### 1. 注册账号
打开 <https://www.oracle.com/cloud/free/>，点「开始免费使用」：
- 填邮箱、姓名、国家（选中国）
- 需要信用卡验证（不会扣费，只是验证身份）
- 注册地址要如实填，电话要能接验证短信

### 2. 创建 ARM 实例
注册完成后登录 Oracle Cloud 控制台：

1. 顶部菜单 → **计算** → **实例** → **创建实例**
2. 名称填 `fupanbox`
3. 镜像选 **Ubuntu 22.04**（或 24.04），架构选 **ARM64**
4. 形状点「更改形状」→ 选 **VM.Standard.A1.Flex**
   - OCPU 选 **4**（免费额度上限）
   - 内存选 **24 GB**
   - 确认显示「始终免费」标签
5. 网络保持默认（会自动创建 VCN）
6. SSH 密钥：
   - 点「生成新密钥对」→ 下载私钥文件（`.key`），**妥善保存**
   - 或上传你已有的公钥
7. 点「创建」，等待实例状态变成「正在运行」

> **如果提示「容量不足」**：这是免费 ARM 供不应求，换个地区（如日本东京、新加坡、韩国首尔）或换个时间段再试，通常早上成功率高。

### 3. 开放端口
1. 实例详情页 → **子网** → 点击默认子网
2. **安全列表** → **添加入站规则**：
   - 源类型：`CIDR` / 源：`0.0.0.0/0`
   - 协议：`TCP` / 目标端口：`80`
3. 保存

再配置系统防火墙（连上服务器后执行，见下一步）。

### 4. 获取公网 IP
实例详情页找到「公共 IPv4 地址」，记下来，比如 `123.456.789.12`。

---

## 二、连接服务器

### 用 Windows 自带 PowerShell（无需装软件）
打开 PowerShell，执行：

```powershell
# 把私钥文件权限改好（重要）
icacls "C:\路径\你的密钥.key" /inheritance:r /grant:r "$env:USERNAME:F"

# 连接（把 IP 和密钥路径换成你自己的）
ssh -i "C:\路径\你的密钥.key" ubuntu@123.456.789.12
```

如果提示确认主机，输入 `yes` 回车。

> 如果 SSH 连接失败，检查安全列表是否开放了 22 端口（默认已开）。

---

## 三、一键部署

连上服务器后，依次执行：

```bash
# 开放系统防火墙 80 端口
sudo iptables -I INPUT -p tcp --dport 80 -j ACCEPT
sudo netfilter-persistent save 2>/dev/null || true

# 下载部署脚本
curl -fsSL https://raw.githubusercontent.com/JZH151/fupan_mvp/main/deploy/setup_oracle.sh -o setup.sh
chmod +x setup.sh

# 执行部署（约 3-5 分钟）
bash setup.sh
```

脚本会自动完成：
- 安装 Python 3.11、Nginx、Git
- 拉取代码到 `/opt/fupanbox`
- 创建虚拟环境并安装依赖
- 配置 systemd 服务（开机自启）
- 配置 Nginx 反向代理（80 端口）

---

## 四、验证

浏览器打开 `http://你的公网IP`，应该看到复盘盒子首页。

如果有问题，查看日志：

```bash
# 服务状态
sudo systemctl status fupanbox

# 实时日志
sudo journalctl -u fupanbox -f

# 重启服务
sudo systemctl restart fupanbox
```

---

## 五、手机使用

1. 手机浏览器打开 `http://你的公网IP`
2. Chrome 菜单 → 「添加到主屏幕」
3. 桌面出现图标，点开全屏使用

页面已经是手机适配版（窄屏优化），底部五个导航入口可用。

---

## 六、日常维护

```bash
# 更新代码（我推送新版本后你执行）
cd /opt/fupanbox && sudo git pull && sudo systemctl restart fupanbox

# 手动刷新数据到最新交易日
# 打开页面后点侧边栏「刷新最新」按钮

# 查看磁盘占用
df -h
```

---

## 七、常见问题

**Q：创建实例一直提示容量不足？**
A：免费 ARM 资源紧张，换地区（东京/新加坡/首尔）或早上重试。也可以先用 x86 免费实例（1核1G，永久免费），部署步骤一样，只是慢一点。

**Q：打开页面一直转圈？**
A：首次启动要初始化 5 个交易日数据（1-3 分钟），耐心等。看日志确认进度：`sudo journalctl -u fupanbox -f`

**Q：数据重启后丢失？**
A：不会。数据库在 `/opt/fupanbox/data/fupan.db`，持久化保存。

**Q：想换域名/加 HTTPS？**
A：可以用免费域名 + Let's Encrypt 证书，需要的话告诉我，我给你配置文件。

---

## 八、费用说明

Oracle Always Free 永久免费额度：
- 4 OCPU ARM + 24 GB 内存（本方案用的）
- 或 2 台 x86 实例（各 1OCPU + 1GB）
- 每月 10 TB 出站流量

正常用量完全在免费范围内，**不会产生费用**。信用卡只是身份验证。
