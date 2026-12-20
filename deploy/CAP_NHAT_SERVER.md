# Cập nhật bản demo PBL6 trên máy ảo Azure

| | |
|---|---|
| Trang web | https://vietnamlaborlaw.japaneast.cloudapp.azure.com |
| Máy ảo | `azureuser@20.48.24.62` (Ubuntu, code ở `~/pbl6`, nhánh `develop`) |
| Hướng dẫn đầy đủ | [docs/DEPLOY.md](../docs/DEPLOY.md) |

Khối lệnh `powershell` gõ trong PowerShell **trên máy Windows của mình**.
Khối lệnh `bash` gõ **trên máy ảo**, sau khi đã SSH vào (dấu nhắc `azureuser@pbl6-vm-jp:~$`).

---

## 0. Cấp quyền SSH cho thành viên mới (làm một lần)

Không gửi file `.pem` qua chat hay email. Mỗi người dùng một key riêng.

**Người mới**, trên Windows:

```powershell
ssh-keygen -t ed25519 -f $env:USERPROFILE\.ssh\pbl6-vm
Get-Content $env:USERPROFILE\.ssh\pbl6-vm.pub
```

Gửi dòng kết quả (bắt đầu bằng `ssh-ed25519 ...`) cho người đang có quyền. Đây là public key, gửi qua chat được.

**Người đang có quyền**, trên máy ảo:

```bash
echo "ssh-ed25519 AAAA...dòng-nhận-được... ten-nguoi-moi" >> ~/.ssh/authorized_keys
```

Thu hồi quyền: xóa dòng tương ứng trong `~/.ssh/authorized_keys`.

---

## 1. Kết nối vào máy ảo

```powershell
ssh -i $env:USERPROFILE\.ssh\pbl6-vm azureuser@20.48.24.62
```

Lần đầu gõ `yes` để xác nhận máy chủ. Thoát bằng `exit`.

Tùy chọn: tạo tên tắt bằng cách thêm vào file `%USERPROFILE%\.ssh\config`

```text
Host pbl6
    HostName 20.48.24.62
    User azureuser
    IdentityFile ~/.ssh/pbl6-vm
    ServerAliveInterval 60
```

Từ đó chỉ cần gõ `ssh pbl6`.

---

## 2. Lấy code mới và build lại

Code mới phải được push lên nhánh `develop` trên GitHub trước. Repo là private, nên lần đầu `git pull` sẽ hỏi
username và password: password là một **Personal Access Token** của GitHub (Settings → Developer settings →
Fine-grained tokens, quyền *Contents: Read-only* cho repo PBL6), không phải mật khẩu GitHub.

```bash
cd ~/pbl6
git pull
docker compose -f docker-compose.prod.yml up -d --build
```

Build lại mất vài phút (lâu hơn nếu có đổi dependency). Trang web vẫn chạy bản cũ cho tới khi container mới khởi động xong.

---

## 3. Kiểm tra sau khi build

```bash
docker compose -f docker-compose.prod.yml ps                  # backend, frontend: running
docker compose -f docker-compose.prod.yml logs --tail 50 backend
curl -I http://127.0.0.1:3000/chat                            # HTTP/1.1 200 OK
```

Sau đó mở trang web trên trình duyệt.

---

## 4. Khi sửa file `.env`

`.env` không có trên GitHub. Sửa trên máy mình rồi gửi lên:

```powershell
scp -i $env:USERPROFILE\.ssh\pbl6-vm <đường-dẫn-repo>\.env azureuser@20.48.24.62:~/pbl6/.env
```

Trên máy ảo, khởi động lại để nhận cấu hình mới:

```bash
cd ~/pbl6
docker compose -f docker-compose.prod.yml up -d
```

---

## 5. Lệnh hay dùng

```bash
docker compose -f docker-compose.prod.yml logs -f backend     # xem log trực tiếp (Ctrl+C để thoát)
docker compose -f docker-compose.prod.yml restart backend     # khởi động lại backend
docker image prune -f                                         # dọn image cũ khi đầy ổ đĩa
df -h /                                                       # xem dung lượng ổ đĩa
```

---

## 6. Lỗi thường gặp

| Lỗi | Cách xử lý |
|---|---|
| `Could not resolve hostname` khi chạy `scp` | Đang gõ trên máy ảo; `scp` phải gõ trong PowerShell trên Windows |
| `Permission denied (publickey)` | Public key chưa được thêm vào `authorized_keys` (mục 0) |
| `Connection timed out` | Máy ảo đang Stopped; nhờ người quản lý bật lại trên Azure Portal |
| `git pull` báo conflict | Không sửa code trực tiếp trên máy ảo. Chạy `git checkout -- . && git pull` (lệnh này **xóa** mọi thay đổi chưa commit trên máy ảo) |
