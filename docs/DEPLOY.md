# Triển khai PBL6 lên máy ảo Azure

Hướng dẫn đưa ứng dụng lên một máy ảo Ubuntu, có tên miền và HTTPS. Bản đang chạy:
https://vietnamlaborlaw.japaneast.cloudapp.azure.com

Máy ảo chỉ chạy **backend + frontend** bằng `docker-compose.prod.yml`. PostgreSQL, Redis, Qdrant, Neo4j, R2, Modal và
LLM vẫn là dịch vụ cloud khai báo trong `.env`, giống khi chạy local.

```text
Trình duyệt ─HTTPS─► Caddy (:443) ─► frontend Next.js (127.0.0.1:3000) ─/api─► backend FastAPI (mạng Docker, :8000)
                                                                                   └─► Qdrant, Neo4j, PostgreSQL, Redis, R2, Modal, LLM (cloud)
```

Các file liên quan:

| File | Vai trò |
|---|---|
| `docker-compose.prod.yml` | Chỉ backend + frontend; frontend chỉ mở `127.0.0.1:3000`; volume giữ file upload, dữ liệu tạm và weights OCR |
| `src/backend/Dockerfile` | Image backend có sẵn OCR (VietOCR, torch CPU) |
| `deploy/setup-vm.sh` | Chuẩn bị máy Ubuntu một lần: swap, Docker, Caddy |
| `deploy/deploy.sh` | Tùy chọn: gửi code đã commit + `.env` từ máy phát triển rồi build lại |
| `deploy/CAP_NHAT_SERVER.md` | Bản tóm tắt cho thành viên nhóm: cấp quyền SSH, kết nối, pull + build lại, kiểm tra |

Quy ước trong tài liệu: `<PUBLIC_IP>` là IP công khai của máy ảo, `<dns-label>` là nhãn DNS đặt cho IP đó.
Lệnh trong khối `powershell` chạy **trên máy Windows**; lệnh trong khối `bash` chạy **trên máy ảo**
(dấu nhắc dạng `azureuser@<tên-máy>:~$`).

---

## 1. Tạo hạ tầng trên Azure

Tài khoản dùng gói **Azure for Students** (credit $100). Azure Portal → **Virtual machines → Create**:

| Mục | Giá trị đã dùng |
|---|---|
| Resource group | `pbl6-jp-rg` |
| Virtual machine name | `pbl6-vm-jp` |
| Region | **Japan East** (xem lưu ý về region bên dưới) |
| Image | Ubuntu Server 24.04 LTS – x64 Gen2 |
| Size | `Standard_B2s_v2`: 2 vCPU, 8 GiB RAM |
| Authentication | SSH public key, user `azureuser`; tải file `.pem` về máy (Azure chỉ cho tải một lần) |
| Networking | NIC network security group **Basic**, cho phép 22 (SSH), 80 (HTTP), 443 (HTTPS); tick *Delete public IP and NIC when VM is deleted* |
| OS disk | 64 GiB Standard SSD (image backend có torch, nặng vài GB) |

**Chọn region:** nhà cung cấp LLM chặn request theo vị trí máy chủ. Từ **East Asia (Hồng Kông)**, Anthropic, OpenAI
và Groq đều trả `403` (đã thử thực tế), trong khi DeepSeek, Qwen bản quốc tế, Moonshot và OpenRouter vẫn gọi được.
Japan East gọi được cả Anthropic, OpenAI và Groq. Trước khi cài gì trên máy mới, SSH vào và kiểm tra bằng key giả:

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://api.anthropic.com/v1/messages -H 'x-api-key: invalid' \
  -H 'anthropic-version: 2023-06-01' -H 'content-type: application/json' \
  -d '{"model":"x","max_tokens":1,"messages":[{"role":"user","content":"hi"}]}'
curl -s -o /dev/null -w '%{http_code}\n' https://api.openai.com/v1/models -H 'Authorization: Bearer invalid'
```

`401` là region được hỗ trợ (chỉ sai key); `403` là bị chặn theo vị trí, nên xóa máy và chọn region khác. Azure không
đổi region của máy đã tạo; muốn chuyển phải tạo máy mới. Region còn hết loại máy nào thì xem ở **See all sizes**
hoặc `az vm list-skus --location <region> --all -o table` trong Cloud Shell.

Embedding chạy local trên máy ảo: đặt `EMBEDDING_BACKEND=local` và `QUERY_EMBEDDING_BACKEND=local` trong `.env`.
Cấu hình lưu trong PostgreSQL cũng có thể chọn local, nhưng mặc định của code là `modal`, nên nếu thiếu hai dòng này mà cấu hình
đã lưu bị mất thì tìm kiếm sẽ lỗi khi Modal app chưa được deploy. Model `bge-m3` (~4,3 GB) được tải một lần vào volume
`ocr_models` (`/app/data/models/huggingface`). Sau mỗi lần backend khởi động lại, câu hỏi đầu tiên chậm thêm vài chục giây
để nạp model vào RAM.

OCR mặc định chạy bằng CPU của máy ảo. Để chuyển sang GPU trên Modal: deploy `scripts/modal_ocr.py` (SYSTEM.md, mục 18), rồi thêm vào
`.env` trên máy chủ `OCR_BACKEND=modal`, `MODAL_TOKEN_ID` và `MODAL_TOKEN_SECRET` (tạo token ở trang Settings của Modal) và chạy lại
`docker compose -f docker-compose.prod.yml up -d --build`.

RAM thực tế khi chạy khoảng 5–7 GB: backend có torch ~1–1,5 GB, `bge-m3` ~2–3 GB, VietOCR khi đang OCR thêm ~1–2 GB,
frontend ~0,3 GB. Vì vậy nên dùng máy 8 GB kèm swap; Azure cho đổi size sau bằng **Size → Resize**.

Sau khi tạo máy, vào **Public IP address** của máy → **Configuration**:

- **Assignment: Static**, để IP không đổi khi tắt/bật máy.
- **DNS name label**: ví dụ `<dns-label>` → tên miền miễn phí `<dns-label>.japaneast.cloudapp.azure.com`.
- **Idle timeout: 15 phút**. Mặc định 4 phút sẽ cắt các câu hỏi chat xử lý lâu (proxy cho phép tới 5 phút).

Nên vào **Cost Management → Budgets** đặt cảnh báo ở 50% và 80% credit.

**Chi phí:** `Standard_B2s_v2` ở Japan East khoảng 80 USD/tháng nếu bật 24/24 (Portal báo 79,57 USD), cộng ổ đĩa và IP tĩnh. Giá thay
đổi theo region và thời điểm; kiểm tra lại trên Azure Pricing Calculator. Bấm **Stop** trên Portal khi không dùng
để ngừng tính tiền máy (ổ đĩa và IP tĩnh vẫn tính phí nhỏ).

---

## 2. Kết nối SSH từ Windows

Đặt file key ở thư mục `.ssh` của người dùng, **không** đặt trong repo:

```powershell
Copy-Item <đường-dẫn-tải-về>\<tên-key>.pem $env:USERPROFILE\.ssh\pbl6-vm.pem
icacls $env:USERPROFILE\.ssh\pbl6-vm.pem /inheritance:r /grant:r "$($env:USERNAME):R"
```

`icacls` chỉ cho tài khoản hiện tại đọc file; OpenSSH trên Windows từ chối key có quyền rộng hơn.

Tạo tên tắt trong `%USERPROFILE%\.ssh\config`:

```text
Host pbl6
    HostName <PUBLIC_IP>
    User azureuser
    IdentityFile C:\Users\<tên-người-dùng>\.ssh\pbl6-vm.pem
    ServerAliveInterval 60
```

Kết nối:

```powershell
ssh pbl6
```

Lần đầu gõ `yes` để xác nhận máy chủ. Thoát bằng `exit`.

Thêm thành viên khác: mỗi người tạo key riêng (`ssh-keygen -t ed25519`) và gửi file `.pub`; người đang có quyền thêm
dòng đó vào `~/.ssh/authorized_keys` trên máy ảo. Không chia sẻ file `.pem`. Các bước cụ thể trong `deploy/CAP_NHAT_SERVER.md`.

Giữ một bản sao key ở nơi an toàn (trình quản lý mật khẩu, USB). Mất key vẫn khôi phục được: Portal → máy ảo →
**Help → Reset password → Reset SSH public key**, dán public key mới; dữ liệu trên máy giữ nguyên. Dùng cách này để
đổi key nếu key từng bị lộ (ví dụ bị dán vào chat hay email).

---

## 3. Chuẩn bị máy ảo (một lần)

Cách nhanh: sau khi có code trên máy (bước 4), chạy `sudo bash deploy/setup-vm.sh`. Script làm đúng ba bước dưới đây
và bỏ qua bước đã có. Hoặc làm thủ công:

```bash
sudo apt update && sudo apt upgrade -y
```

**Swap 4 GB** (dự phòng khi build image và OCR):

```bash
sudo fallocate -l 4G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h          # dòng Swap: 4.0Gi
```

**Docker + Compose:**

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker $USER
exit             # đăng nhập lại để quyền docker có hiệu lực
```

```bash
docker --version && docker compose version
```

**Caddy** (reverse proxy, tự xin chứng chỉ Let's Encrypt):

```bash
sudo apt install -y debian-keyring debian-archive-keyring apt-transport-https
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo apt update && sudo apt install -y caddy
```

---

## 4. Đưa code và `.env` lên

Trên máy ảo:

```bash
git clone -b develop https://github.com/ngocminh1511/PBL6.git pbl6
cd pbl6
```

Repo private thì Git hỏi mật khẩu: dùng **Personal Access Token** (GitHub → Settings → Developer settings →
Fine-grained tokens, chỉ quyền *Contents: Read-only* cho repo này), không dùng mật khẩu GitHub.

`.env` chứa mật khẩu dịch vụ nên không có trên GitHub. Mở **một cửa sổ PowerShell mới trên Windows** và gửi lên:

```powershell
scp <đường-dẫn-repo>\.env pbl6:~/pbl6/.env
```

Quay lại cửa sổ SSH:

```bash
chmod 600 ~/pbl6/.env
```

---

## 5. Build và chạy

```bash
cd ~/pbl6
docker compose -f docker-compose.prod.yml up -d --build      # lần đầu 15–25 phút
docker compose -f docker-compose.prod.yml ps                 # backend và frontend: running
docker compose -f docker-compose.prod.yml logs --tail 50 backend
curl -I http://127.0.0.1:3000/chat                           # HTTP/1.1 200 OK
```

`curl -I http://127.0.0.1:3000/` trả `307` sang `/chat`; đó là hành vi đúng của trang chủ.
`.env` thiếu `DATABASE_URL` thì Compose dừng ngay với thông báo lỗi.

---

## 6. Tên miền và HTTPS

```bash
sudo tee /etc/caddy/Caddyfile > /dev/null <<'EOF'
<dns-label>.japaneast.cloudapp.azure.com {
	encode gzip
	request_body {
		max_size 60MB
	}
	reverse_proxy 127.0.0.1:3000
}
EOF
sudo systemctl reload caddy
sudo systemctl status caddy --no-pager | head -5    # active (running)
```

Backend giới hạn file upload 50 MB (`MAX_UPLOAD_BYTES`), nên Caddy cho phép tới 60 MB. Chưa có tên miền thì thay dòng
đầu bằng `:80` và mở `http://<PUBLIC_IP>`.

Kiểm tra từ máy bất kỳ:

```powershell
curl.exe -I https://<dns-label>.japaneast.cloudapp.azure.com/chat     # 200, chứng chỉ hợp lệ
curl.exe -s https://<dns-label>.japaneast.cloudapp.azure.com/api/health
```

`http://` tự chuyển sang `https://`. Lần truy cập đầu có thể chậm 10–30 giây vì Caddy đang xin chứng chỉ.

---

## 7. Cập nhật phiên bản

Trên máy ảo:

```bash
cd ~/pbl6 && git pull
docker compose -f docker-compose.prod.yml up -d --build
```

Sửa `.env` trên máy phát triển thì gửi lại bằng `scp` như bước 4 rồi chạy lại lệnh `up -d --build`.
Các volume `runtime_data`, `upload_data`, `ocr_models` được giữ qua mỗi lần build.

**Tùy chọn:** từ Git Bash trên máy phát triển, `bash deploy/deploy.sh <PUBLIC_IP> <key.pem> <dns-label>.japaneast.cloudapp.azure.com`
gửi code đã commit (HEAD, không cần quyền GitHub trên máy ảo) cùng `.env`, ghi Caddyfile rồi build lại. Thay đổi chưa
commit không được gửi.

Lệnh vận hành thường dùng:

```bash
docker compose -f docker-compose.prod.yml logs -f backend     # xem log trực tiếp, Ctrl+C để thoát
docker compose -f docker-compose.prod.yml restart backend
docker system df                                              # dung lượng image/volume
docker image prune -f                                         # xóa image cũ sau nhiều lần build
```

---

## 8. Xử lý sự cố

| Hiện tượng | Nguyên nhân / cách xử lý |
|---|---|
| `ssh: Could not resolve hostname pbl6` khi chạy `scp` | Lệnh đang chạy **trên máy ảo**. `scp` và `ssh pbl6` phải chạy trong PowerShell trên Windows |
| `Connection timed out` | Máy ảo đang Stopped (Portal → Start) hoặc thiếu rule cổng 22 trong Networking |
| `Permission denied (publickey)` | Sai user (kiểm tra `User` trong `.ssh/config`) hoặc sai file key |
| `UNPROTECTED PRIVATE KEY FILE` | Chạy lại lệnh `icacls` ở bước 2 |
| Backend không kết nối PostgreSQL | Thêm `<PUBLIC_IP>` vào danh sách IP được phép của dịch vụ PostgreSQL (Aiven: *Allowed IP addresses*); kiểm tra service đang chạy |
| Build bị dừng, `Killed` hoặc máy treo | Thiếu RAM: kiểm tra swap bằng `free -h`, hoặc tăng size máy |
| Chat báo `PermissionDeniedError` / `HTTP 403` ở mọi bước gọi LLM, dù local chạy được | Nhà cung cấp LLM chặn region của máy ảo (ví dụ Anthropic, OpenAI chặn Hồng Kông). Kiểm tra bằng lệnh `curl` ở bước 1; đổi nhà cung cấp hoặc chuyển máy sang region được hỗ trợ |
| Chat bị ngắt sau khoảng 4 phút | Tăng Idle timeout của Public IP (bước 1) |
| Trình duyệt báo lỗi chứng chỉ | DNS label chưa trỏ đúng IP, hoặc cổng 80/443 chưa mở; xem `sudo journalctl -u caddy --no-pager -n 50` |
| Mục Cấu hình hệ thống thiếu các cấu hình LLM đã lưu | Backend chưa kết nối PostgreSQL; các cấu hình đó nằm trong database và hiện lại khi kết nối được |

---

## 9. Bảo mật

- Không commit `.env` hay `*.pem`; cả hai đã có trong `.gitignore` và `.dockerignore`. `.env` không được đưa vào image.
- Chỉ mở cổng 22/80/443. Backend không mở cổng ra ngoài; frontend chỉ nghe trên `127.0.0.1`.
- `.env` trên máy ảo để quyền `600`.
- `DEMO_MODE=true` cho phép dùng trang cấu hình không cần đăng nhập (docs/SYSTEM.md, mục 13). Với bản công khai lâu dài,
  cân nhắc tắt demo và cấu hình `JWT_SECRET`.
- Đổi SSH key ngay nếu key bị lộ (bước 2).
