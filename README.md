# AI Job Hunter — Workspace v2 (`AI_Agents(2)`)

Dự án phát triển hệ thống **AI Job Hunter** gồm 5 agent cố định chạy trên **Google Colab** và hiển thị kết quả đồng bộ qua **Dashboard localhost**.

Tài liệu chuẩn duy nhất của dự án:
- Đặc tả sản phẩm & luồng agent: [SPEC.md](SPEC.md)
- Quy tắc cho coding agent: [agents.md](agents.md)

---

## 1. Tách biệt hai môi trường chạy

1. **VS Code / Coding Agent (AI Engineer — Offline):**
   - Chỉ viết/sửa code Python trong `src/`, `scripts/`, `tests/` và cập nhật tài liệu.
   - Kiểm thử offline bằng fixture giả lập / injected transport.
   - **Không** sửa tay file `.ipynb`, **không** tự chạy tìm job live, **không** gọi LLM API thật, **không** đọc/sửa dữ liệu CV/Profile thật hoặc API key.

2. **Google Colab (Product Runtime — User-Run):**
   - Người dùng tự mở `notebooks/AI_Job_Hunter_Colab_Agent.ipynb` trên Colab, gắn Secret `TEAMSOCLO_API_KEY`, mount Google Drive và bấm chạy.
   - Thực thi luồng: `Discovery → Curator → Matcher → Shortlist → Writer ↔ Reviewer (tối đa 30 vòng)` và lưu kết quả/checkpoint lên Drive.

3. **Dashboard Localhost (Read-Only / Review Mirror):**
   - Đọc dữ liệu đã đồng bộ từ Google Drive về máy để người dùng xem `All_Jobs`, `Shortlist`, `Low_Match`, log tranh luận Writer–Reviewer, hồ sơ và link nộp.
   - Dashboard không có quyền gọi model/API hoặc chạy agent.

---

## 2. Cấu trúc thư mục

```text
AI_Agents(2)/
├── README.md
├── SPEC.md                           # Đặc tả bắt buộc (nguồn chuẩn cao nhất)
├── agents.md                         # Quy tắc làm việc cho coding agent
├── requirements.txt
├── notebooks/
│   └── AI_Job_Hunter_Colab_Agent.ipynb   # Sinh tự động bằng script; không sửa tay
├── src/
│   ├── config.py                     # Cấu hình API (https://gpt.teamsoclo.site/), model, đường dẫn Drive
│   ├── core/                         # Các module tiện ích tái sử dụng (Excel, extraction, dedup, dashboard)
│   └── agents/                       # 5 agent cố định + pipeline điều phối & checkpoint
├── dashboard/                        # Giao diện web tĩnh cho localhost dashboard
├── scripts/
│   ├── build_notebook.py             # Script sinh file .ipynb từ template mỏng
│   └── run_dashboard.py              # Khởi chạy dashboard localhost đọc dữ liệu đã đồng bộ
├── reference/                        # Code cũ giữ làm tham khảo prompt/UI, KHÔNG import chạy
└── tests/                            # Unit test offline (mock / synthetic fixtures)
```

---

## 3. Quy ước tích hợp cho `src/core/` (tránh lỗi từ repo cũ)

Các file trong `src/core/` được trích từ phiên bản trước để tái sử dụng, nhưng khi triển khai cần tuân thủ đúng `SPEC.md`:

- **Excel dùng chung:** Chuẩn hóa theo 3 sheet `All_Jobs`, `Shortlist`, `Low_Match` (sửa lại các hàm đọc/ghi sheet cũ trong `feedback.py` / `export.py` nếu còn tên cũ).
- **Dashboard:** Giữ `dashboard_server.py` độc lập với `agent_core.py` cũ; không copy ngược `agent_core.py`, `writer_service.py` hoặc `model_runtime.py` cũ vào dự án này.
- **Profile & Approval:** Đọc nguồn Profile từ `G:\My Drive\AI_Agents(2)\Profile` (trên máy) hoặc `/content/drive/MyDrive/AI_Agents(2)/Profile` (trên Colab); giữ cơ chế xác nhận/approval theo lượt chạy nhưng phải hỗ trợ đủ vòng lặp `Writer ↔ Reviewer` tối đa 30 vòng theo `SPEC.md`.
- **Thư mục `reference/`:** Chỉ đọc để tham khảo mô tả vai trò hoặc layout UI, không import vào runtime.

---

## 4. Dữ liệu riêng tư (Private Data)

Không đưa lên public GitHub hoặc bộ nhớ ngữ cảnh:
- Tài liệu trong thư mục `Profile`, CV cá nhân, facts đã xác nhận.
- `TEAMSOCLO_API_KEY` hoặc bất kỳ token/credential nào.
- File Excel kết quả thật, checkpoint, approval, ledger và bộ hồ sơ ứng tuyển đã sinh ra.

---

## 5. Lệnh thường dùng (Engineering & Local Review)

- **Sinh lại Colab notebook từ code Python:**
  ```powershell
  python scripts/build_notebook.py
  ```
- **Chạy kiểm thử offline (mock/fixture):**
  ```powershell
  python -I -B -m unittest discover -s tests -v
  ```
- **Mở Dashboard localhost xem dữ liệu đã đồng bộ:**
  ```powershell
  python scripts/run_dashboard.py --data-dir <duong_dan_du_lieu_dong_bo> --open
  ```