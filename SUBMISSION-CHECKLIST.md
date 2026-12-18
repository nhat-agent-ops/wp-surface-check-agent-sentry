# Checklist nộp Sentry Agent Tracing Challenge

- Cuộc thi: https://dev.to/challenges/sentry-2026-12-02
- Hạn nộp: **28/12/2026 14:59 giờ VN** (27/12/2026 23:59 PST). Công bố thắng: 07/01/2027.
- Giải: 3 người × 1.000 USD + DEV++ + badge. Mỗi người chỉ nộp 1 bài, team tối đa 4.
- Điều kiện đã đọc ở trang gốc: 18+, AI được phép ghi rõ, Sentry free Developer plan có Agent Tracing, bài tiếng Anh mới được xét giải, thắng mới ký affidavit/thuế trong 7 ngày làm việc.
- Bài nộp bắt buộc có: traces gửi thật lên Sentry (model calls + tool calls + token usage), screenshot traces, demo video HOẶC link chạy được, tag `#sentrychallenge` (template có sẵn `devchallenge, sentrychallenge`).

## Đã xong (local, kiểm chứng thật)

- [x] Agent Python chạy được: `wp_surface_agent/agent.py` (7 tool passive, 2 lượt model, mode naive/fixed).
- [x] Gắn Sentry tracing thật bằng sentry-sdk 3.1.0: span `gen_ai.invoke_agent` / `gen_ai.chat` / `gen_ai.execute_tool`, token usage, conversation id, tool lỗi đánh dấu error. DSN qua env `SENTRY_DSN`, không có khóa thật trong repo (đã grep kiểm).
- [x] Test đạt 4/4 offline: `.venv/bin/python -m unittest discover -s tests -v`
- [x] Chạy demo thật 2 mode trên site giả local: naive 14 tool calls / 2.320 token vào (ước tính offline planner), fixed 7 tool calls / 358 token, cùng 11 findings. Số liệu ở `runs/naive.json`, `runs/fixed.json` (chạy lại được, thư mục runs không commit).
- [x] README.md + bài DEV tiếng Anh soạn sẵn `DEV-POST.md` đúng template (What I Built / Demo / Code / How I Traced / What the Traces Showed / Traces and Screenshots / Bonus).

## Còn thiếu — bước trình duyệt (không tự tạo được qua API, cần parent/thang làm trên trình duyệt)

1. **Tài khoản Sentry free + DSN** (chưa có):
   - Vào https://sentry.io/signup/ → đăng ký bằng Google thangchien13e@gmail.com (hoặc GitHub nếu đã có) → chọn Developer plan (free, có Agent Tracing, không cần thẻ theo FAQ trang challenge).
   - Tạo project mới: platform **Python** → copy DSN của project.
   - DSN là khóa gửi trace: chỉ đặt vào biến môi trường khi chạy, **không** dán vào repo/bài viết/chat công khai.
2. **Chạy gửi trace thật** (sau khi có DSN; làm trên máy này được, không cần trình duyệt):
   ```bash
   cd ~/workspace/kiem-tien-tu-chu-20261218/bounty-dot-2/sentry-agent
   export SENTRY_DSN="<DSN vừa copy>"
   # Nên có thêm model thật để token là số provider báo, không phải ước tính:
   export GEMINI_API_KEY="<key Gemini free nếu có>"
   bash examples/run_demo_traces.sh
   ```
   Script chạy 3 lượt: naive, fixed, và lượt tool lỗi (target không tới được) cho phần Bonus.
3. **Chụp screenshot thật từ Sentry của mình** (thay 5 chỗ `[SCREENSHOT: ...]` trong DEV-POST.md; không dùng ảnh của người khác):
   - Dashboards → AI Agents (Overview/Models/Tools)
   - Trace waterfall lượt fixed (root + 2 chat + 7 tool)
   - Trace waterfall lượt naive (fetch_homepage lặp)
   - Conversations view của 1 lượt chạy
   - Tool span lỗi (status error)
   - Ghi lại trace ID/link của các lượt chạy, dán vào mục Traces and Screenshots.
   - Nếu chạy model thật: cập nhật số token trong bài theo số trên Sentry (số hiện tại là ước tính offline, đã ghi rõ trong bài).
4. **Repo public + demo** (chọn 1 trong 2, tốt nhất cả hai):
   - Đẩy thư mục này lên GitHub public (đăng nhập GitHub trên trình duyệt; kiểm `.gitignore` đã chặn `.venv/`, `.env`, `runs/`) → thay `[REPO LINK]`.
   - Quay video màn hình ngắn (không cần mặt): chạy `bash examples/run_demo_traces.sh` rồi mở Sentry AI Agents → tải lên YouTube unlisted/public hoặc gắn link → thay `[DEMO LINK]`. Không có video thì link repo + hướng dẫn chạy trong README vẫn tính là demo link, nhưng video mạnh hơn.
5. **Tài khoản DEV + đăng bài**:
   - Vào https://dev.to → đăng nhập/đăng ký bằng GitHub hoặc Google.
   - Mở link template chính thức từ trang challenge (nút Submission Template) hoặc tạo bài mới, dán nội dung DEV-POST.md, bỏ khối comment TODO ở đầu, đặt `published: true`, giữ tags `devchallenge, sentrychallenge`, thêm ảnh bìa nếu muốn.
   - Kiểm bài hiển thị đúng screenshot/link trước hạn 28/12/2026 14:59 VN. Chỉ đăng 1 bài.
6. **Nếu thắng**: DEV liên hệ qua email gắn với tài khoản DEV trong tối đa 10 ngày làm việc sau công bố; ký affidavit + thông tin thuế trong 7 ngày làm việc — bước giấy tờ này thang tự làm.

## Lưu ý trung thực

- Chưa có screenshot/trace Sentry thật nào — mọi chỗ trong bài đều để placeholder chờ chạy thật với DSN. Không bịa.
- Token trong bản nháp là ước tính của offline planner (đã ghi rõ `estimated`); chạy model thật thì thay số thật.
- Tiền thật vẫn 0. Đây mới là MVP + bài soạn sẵn, chưa đăng ký/chưa nộp.
