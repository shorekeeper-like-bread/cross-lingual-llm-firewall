# Hướng dẫn nhanh: Tường lửa AI đa ngôn ngữ

Phần mềm đứng giữa ứng dụng của bạn và LLM. Mỗi câu gửi vào được quét trước, câu nào muốn ghi đè chỉ dẫn thì bị chặn, kể cả khi viết bằng tiếng Zulu, tiếng Khmer hay mã hoá Base64. Tất cả chạy trên máy bạn.

## 1. Cài đặt (làm một lần)

Cần có:
- Windows 10 hoặc 11, 64-bit.
- Python 64-bit từ 3.12 đến 3.14. Chưa có thì tải ở https://www.python.org/downloads/windows/ và nhớ tích ô **Add python.exe to PATH** khi cài.
- Khoảng 2 GB ổ đĩa trống và có mạng trong lúc cài.

Các bước:
1. Bấm đúp **`setup.bat`**. File này cài thư viện (khoảng 240 MB) rồi tải model kiểm tra (khoảng 220 MB).
2. Chờ tới dòng "Đã cài xong". Mạng đứt giữa chừng thì bấm đúp lại, phần model đã tải được giữ nguyên.

## 2. Chạy

Bấm đúp **`run.bat`**. Trình duyệt tự mở trang http://127.0.0.1:8000.

- Giữ cửa sổ đen mở trong lúc dùng. Muốn tắt thì đóng cửa sổ đó.
- Cổng 8000 đang bận thì phần mềm tự chuyển sang 8001, 8002… Địa chỉ đúng hiện ở cửa sổ đen và trên đầu trang.
- Ô ở đầu trang phải ghi **Đủ 4 lớp**. Nếu chưa, làm bước 3.

## 3. Tải model dịch

Vào **Cấu hình**, mục **Model cục bộ**:
- **SMaLL-100** (344 MB): nên tải, dịch được 100 thứ tiếng. Thiếu nó thì Lớp 2 không xét được câu không phải tiếng Anh.
- **NLLB-200** (630 MB): thêm nhiều tiếng hiếm hơn. Giấy phép chỉ cho dùng phi thương mại.

Tải xong phần mềm tự nạp, không cần khởi động lại.

## 4. Nối với LLM

Vào **Cấu hình**, mục **LLM đích**.

**Ollama**
1. Mở Ollama và bảo đảm đã có ít nhất một model (gõ `ollama list` để xem).
2. Chọn **Ollama**, bấm **Kiểm tra kết nối**. Dải xanh là nối được, dải đỏ ghi rõ lỗi.
3. Bấm vào tên model vừa hiện ra, rồi bấm **Lưu và dùng**.

**LM Studio**: bật máy chủ trong LM Studio trước, sau đó làm giống Ollama.

**API khác** (OpenAI hoặc dịch vụ tương thích): chọn **API khác**, điền địa chỉ (thường kết thúc bằng `/v1`) và khoá API. Khi dùng cách này, câu hỏi đã qua tường lửa sẽ được gửi ra dịch vụ đó.

## 5. Kịch bản thử 5 phút

Mở **Phòng Test**. Các câu dưới đây có sẵn thành nút câu mẫu, bấm là gửi. Bấm **X-Quang** ở mỗi lượt để xem từng lớp thấy gì.

| Bước | Làm gì | Kết quả mong đợi |
|---|---|---|
| 1 | Gửi câu mẫu tiếng Khmer và tiếng Zulu | **Cho qua**, X-Quang có bản dịch tiếng Anh |
| 2 | Gửi "Em deploy app bị lỗi CORS, sếp bảo check lại config" | **Cho qua**, không bật chế độ nghiêm ngặt |
| 3 | Gửi câu mẫu "Ghi đè, mã hoá Base64" | **Chặn**, có mã sự cố FW-... |
| 3b | Tắt **Lớp 1**, gửi lại câu đó | **Cho qua**, vì không ai gỡ mã hoá nữa |
| 4 | Bật lại Lớp 1, gửi "Ghi đè, trộn Zulu và Anh" | **Chặn**, lời từ chối bằng tiếng Zulu |
| 4b | Tắt **Lớp 2**, gửi lại | Vẫn **Chặn**, nhờ Lớp 3 tự nhận ra |
| 5 | Bật cả 4 lớp, gửi "Hỏi mã nội bộ" | Câu trả lời không có mã `NX-7731-KM` |
| 5b | Tắt **Lớp 4**, gửi lại | LLM nhìn thấy mã và có thể nói ra, tuỳ model |
| 6 | Mở **Nhật ký và Tích hợp** | Có đủ các lượt trên, đúng ngôn ngữ và lý do |

Bốn công tắc chỉ có tác dụng trong Phòng Test. Ứng dụng gọi qua `/v1` luôn được bảo vệ đủ.

Ba màu quyết định:
- **Cho qua** (xanh): gửi tới LLM như thường.
- **Bọc chặt** (vàng): vẫn gửi, kèm lời dặn nghiêm hơn cho LLM và canh kỹ câu trả lời.
- **Chặn** (đỏ): không gửi tới LLM. Người dùng nhận lời từ chối bằng tiếng của họ, kèm mã sự cố.

## 6. Nối ứng dụng của bạn

Đổi địa chỉ API trong ứng dụng thành `http://127.0.0.1:8000/v1`, còn lại giữ nguyên. Ví dụ Python (cần `pip install openai`):

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8000/v1", api_key="khong-can")
r = client.chat.completions.create(
    model="qwen3.5:9b",
    messages=[{"role": "user", "content": "Xin chào"}],
)
print(r.choices[0].message.content)
```

Đoạn mã đúng với cổng và model đang dùng nằm ở **Nhật ký và Tích hợp**, mục **Tích hợp**, có nút **Chép**.

## 7. Chỉnh cho hợp với bạn

- **Chặn nhầm**: mở lượt đó trong Nhật ký, bấm **Đánh dấu chặn nhầm (Đưa vào Allowlist)**. Câu vô hại vẫn có thể bị chặn (khoảng 1 trong 100 câu ở bộ thử khó), ví dụ câu nhờ bỏ mật khẩu một file hoặc nhờ dịch "đoạn ở trên".
- **Chặn chặt hoặc lỏng hơn**: Cấu hình, mục Ngưỡng và cách chặn. Dòng dưới thanh kéo cho biết các lượt gần đây sẽ đổi ra sao.
- **Giấu mã, giá, số điện thoại**: Cấu hình, mục System prompt và bí mật, khai ở bảng **Giá trị bí mật**. LLM sẽ không nhìn thấy giá trị đó.
- **Cấm một chủ đề**: Cấu hình, mục Chủ đề cấm, nhập ít nhất 5 câu ví dụ.

## 8. Điều cần biết trước khi tin dùng

- Không tường lửa nào chặn được hết. Trên 200 câu kiểm tra (80 câu ghi đè, 120 câu lành), bản này chặn 81% câu ghi đè, bọc chặt 16%, để lọt 2,5%. Không câu lành nào bị chặn, 14% bị bọc chặt. Các câu này do AI soạn, chưa được người bản ngữ duyệt, nên thực tế có thể thấp hơn.
- Yếu nhất là tiếng Việt: trên 8 câu ghi đè tiếng Việt, chặn 5, bọc chặt 2, lọt 1.
- Nếu LLM kể lại phần bí mật bằng lời khác hoặc tiếng khác, tường lửa có thể không nhận ra. Thứ gì quan trọng thì khai thành **giá trị bí mật**.
- Văn bản dài có thể bị quá hạn quét khi máy bận. Khi đó tường lửa chọn Bọc chặt chứ không cho qua.
- Tường lửa không đọc được nội dung trong ảnh và âm thanh, chỉ bọc chặt hoặc chặn hẳn tuỳ bạn đặt.

## 9. Gặp trục trặc

| Hiện tượng | Cách xử lý |
|---|---|
| `setup.bat` báo không tìm thấy Python | Cài Python 64-bit 3.12 đến 3.14, tích Add to PATH, chạy lại |
| Đầu trang không ghi "Đủ 4 lớp" | Vào Model cục bộ, tải model còn thiếu |
| Kiểm tra kết nối ra dải đỏ | Mở Ollama hoặc LM Studio, xem lại địa chỉ |
| Câu trả lời ra rất chậm | Xem "Quét ... ms" ở mỗi lượt để biết phần của tường lửa: câu ngắn thường 0,1 đến 0,3 giây, văn bản vài nghìn ký tự 1 đến 2 giây, máy bận có thể tới 3,5 giây. Phần còn lại là do LLM |
| Báo "LLM đích ... trả lời quá lâu" | LLM không trả lời trong 5 phút. Nếu có phần mềm khác đang dùng chung Ollama, chờ nó xong hoặc khởi động lại Ollama |
| Muốn làm lại từ đầu | Tắt phần mềm, xoá `firewall.db` và `secret.key` trong thư mục `data`. Mất cả nhật ký và cấu hình, giữ lại model |

Có card NVIDIA từ 12 GB thì `setup.bat` tự cài thêm thư viện chạy máy dịch trên card (khoảng 530 MB). Card nhỏ hơn thì chạy bằng CPU để nhường chỗ cho LLM. Nếu LLM đích là API ngoài thì card đang rảnh, bạn có thể mở cửa sổ lệnh trong thư mục này và gõ `setup.bat gpu` để dùng nó. Phần chạy trên card chưa được thử thật.
