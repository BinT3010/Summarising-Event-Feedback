# Event Feedback Analysis

Ứng dụng tóm tắt phản hồi sau sự kiện, trả lời hai câu hỏi khác nhau (theo báo cáo *Applying Computational Thinking*):

| Bên liên quan | Câu hỏi | Đơn vị đếm đúng |
|---|---|---|
| Organisers | Bao nhiêu **người** gặp từng vấn đề? | Người gửi khác nhau |
| Technical team | Bao nhiêu **sự cố**, ở đâu, gồm phản hồi nào? | Sự cố riêng biệt + phản hồi liên kết |

## Chạy

Chỉ cần **Python 3.10+**, không phải cài thêm thư viện.

```bash
python server.py              # mở http://127.0.0.1:8000 trong trình duyệt
python cli.py data/sample_feedback.csv     # báo cáo ngay trên terminal
python -m unittest discover -s tests       # chạy 37 unit test
```

## Cấu trúc

```
analyzer/
  normalize.py   chuẩn hoá phòng ("room a", "A", "Rm A" -> "Room A"; trống -> None),
                 thời gian (09:10, 2:20 PM, 14h20, 2025-06-12 14:20…), người gửi, độ giống văn bản
  classifier.py  NLP từ khoá có trọng số -> Problem_Type (multi-label, có bằng chứng, bỏ qua lời khen)
  pipeline.py    thuật toán chính: đếm người + gom sự cố + xếp chỗ phản hồi thiếu phòng
  io.py          đọc CSV/TSV/JSON (tự nhận tên cột), xuất CSV
server.py        web server (http.server) + REST API
cli.py           giao diện dòng lệnh
static/          giao diện web (HTML/CSS/JS thuần)
data/            dữ liệu mẫu đúng như đề bài
tests/           unit test
```

## Thuật toán

1. **Chuẩn hoá**: phòng, thời gian, người gửi. Người gửi được nhận diện theo thứ tự ưu tiên: `respondent_id` → email → tên (không phân biệt hoa thường, bỏ dấu). Phản hồi ẩn danh được tính là một người riêng để không gộp nhầm.
2. **Phân loại**: tách phản hồi thành các mệnh đề, rồi cộng điểm từ khoá cho từng loại vấn đề. Từ khoá *mạnh* được 2 điểm, từ khoá *mơ hồ* được 1 điểm, và cần ≥ 2 điểm mới gán loại. Vì vậy "Speaker was crackling" được tính là Audio, còn "The speaker was boring" thì không. Mệnh đề chỉ khen (ví dụ "audio was great but wifi dropped") bị bỏ qua phần khen.
3. **Nhận diện mẫu**:
   - *Duplicate Sender*: cùng người báo cùng vấn đề nhiều lần, chỉ tính 1 người.
   - *Near-identical*: cùng người gửi lại nội dung gần như y hệt.
   - *Different Wording / Same Issue*: người khác báo cùng lỗi bằng câu chữ khác (độ trùng từ < 50%).
4. **Đếm người**: với mỗi vấn đề, đếm số người gửi khác nhau (*Unique attendees*) trên toàn sự kiện và tổng số phản hồi (*Total mentions*). Kết quả được tách thành *người đã định danh + phản hồi ẩn danh*; phần ẩn danh là cận trên vì một người ẩn danh có thể gửi nhiều lần.
5. **Gom sự cố**: các phản hồi **đã biết phòng** thuộc cùng một sự cố khi cùng vấn đề, cùng phòng, cùng ngày và cùng **khung giờ hoặc cùng session**. Có thể đặt thêm khoảng cách tối đa giữa hai báo cáo liên tiếp. Các sự cố này có Confidence = **confirmed**.
6. **Xếp chỗ phản hồi thiếu phòng/giờ**: tìm các sự cố cùng vấn đề và gần về thời gian (cùng khung giờ, cách ≤ 60 phút, hoặc cùng session).
   - Có đúng 1 ứng viên: gắn với Link_Confidence = **tentative** và đưa vào hàng chờ xác minh. Overall_Confidence của sự cố vẫn là **confirmed** vì sự cố đó có ít nhất 1 link confirmed (đúng quy tắc trong báo cáo).
   - Có 0 hoặc nhiều hơn 1 ứng viên: **unresolved** (chờ xếp chỗ). Nếu có ứng viên thì liệt kê ra.
7. **Xác minh** (trên giao diện): *Confirm* / *Link to INC-xx* đổi Confidence thành confirmed, *Keep separate* tách thành sự cố riêng, *Set room* cho phép điền phòng thật. Hệ thống tự phân tích lại sau mỗi thao tác.

Kết quả với dữ liệu mẫu:
- **Audio**: 3 người, 4 lượt nhắc (Alice chỉ tính 1 lần).
- **INC-01** (Room A, buổi sáng, gồm F-101, F-102, F-103) đã xác nhận.
- **INC-02** (F-104, trống phòng, buổi chiều) ở trạng thái chờ xếp chỗ, được tách riêng khỏi INC-01 vì khác khung giờ và phòng chưa xác nhận.
- **INC-03** (Room B, Visual / Projector) và **INC-04** (Room C, Connectivity).

## Định dạng dữ liệu nhập

CSV (dấu phân cách `,` `;` hoặc tab) hoặc JSON (mảng các object). Tên cột được nhận diện linh hoạt, ví dụ:
`id / response id`, `respondent_id`, `attendee / name`, `email`, `time / timestamp / submitted at`,
`room / location`, `session`, `text / feedback / comment`, `category` (tuỳ chọn, để gán loại vấn đề thủ công).

## Khuyến nghị (theo báo cáo)

Nên đặt Room, Session và Respondent ID là trường **bắt buộc** trong form phản hồi. Khi đó gần như không còn phải suy luận ở bước 5–6, và số liệu đáng tin cậy hơn.
