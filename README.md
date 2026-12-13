# Xưởng Giấy

Trang web chạy trên máy để làm phim hoạt hình giấy ngắn (TikTok / Reels / Shorts) theo đúng quy trình trong bài
hướng dẫn "làm video hoạt hình bằng Claude": **kịch bản → lồng tiếng Việt → tạo hình → ghép hình + tiếng + phụ đề**.

## Mở ứng dụng

.\.venv\Scripts\python.exe -m uvicorn server.app:app --host 127.0.0.1 --port 8765

Bấm đúp `start.bat`, trình duyệt sẽ mở <http://127.0.0.1:8765>. Lần đầu trên máy mới thì chạy `cai-dat.bat` trước.

## Hai phong cách

| | Papercraft | Giấy bồi vẽ tay |
|---|---|---|
| Hình do ai làm | Claude Code + skill `papercraft` viết cảnh giấy pop-up 3D bằng code | FLUX.1-dev + LoRA giấy vẽ ảnh, Wan2.2 làm chuyển động (qua ComfyUI) |
| Cần GPU | Không | Có, nên từ 12 GB |
| Cần thêm | Claude Code đã đăng nhập, Google Chrome | Một máy chủ ComfyUI (nhập địa chỉ trong Cài đặt) |

Cả hai cùng dùng VieNeu-TTS để lồng tiếng Việt và ffmpeg để ghép phim.

## Các bước trong ứng dụng

1. **Ý tưởng.** Tự viết, bấm "Gợi ý ý tưởng cho tôi", hoặc chọn một xu hướng ở mục "Bắt trend" để đạo diễn biến thành
   ý tưởng phim. Nguồn xu hướng miễn phí: Google Trends, Wikipedia, Apple Music, Hacker News (YouTube cần key miễn phí).
   Chọn luôn **thời lượng** (30 giây tới 3 phút) và **giọng kể** (sâu lắng, cảm động, hài hước, phiêu lưu, kiến thức).
2. **Kịch bản.** Với phim từ 1 phút, đạo diễn lập **dàn ý cốt truyện** trước (nhân vật muốn gì, trở ngại, lựa chọn, cao
   trào, chi tiết cài ở đầu và trả ở cuối) rồi mới viết phân cảnh. Mỗi cảnh có nhịp truyện, hình ảnh, lời kể, chuyển
   động; kèm hồ sơ nhân vật, bảng màu và thông điệp. Sửa trực tiếp, tự lưu. Cảnh để trống lời kể là một nhịp không lời.
3. **Lồng tiếng.** Chọn giọng VieNeu-TTS, nghe thử, đọc từng cảnh. Giọng đọc từng câu một nên phụ đề khớp đúng từng câu.
   Độ dài mỗi cảnh lấy theo độ dài câu đọc.
4. **Tạo hình.**
   - Papercraft: bấm "Dựng thế giới giấy" (dùng hạn mức Claude của bạn). Phim trên 6 cảnh được dựng **làm nhiều đợt**,
     mỗi đợt 3–4 cảnh và mất 15–40 phút; tiến độ được lưu sau từng đợt, dừng giữa chừng thì bấm "Dựng tiếp các cảnh còn
     lại". Xem trước trực tiếp, gửi yêu cầu chỉnh sửa, rồi "Render các cảnh".
   - Giấy bồi: "Vẽ tất cả bằng FLUX" rồi "Làm chuyển động bằng Wan2.2". Không có GPU thì tải ảnh của bạn lên từng cảnh
     và dùng "Chuyển động nhẹ".
5. **Ghép phim.** Xuất cùng lúc **hai bản**: có phụ đề và không phụ đề, kèm file `.srt` / `.vtt`. Công tắc "Phụ đề:
   Bật/Tắt" dưới khung xem đổi qua lại giữa hai bản. Chọn được cỡ chữ; thêm nhạc nền nếu muốn. MP4 H.264, −14 LUFS.
   Phim không dừng cụt ở chữ cuối: cảnh cuối giữ hình thêm 1,4 giây sau câu kết rồi hình và tiếng cùng mờ dần.

## Một nút làm hết, và bốn bước luôn khớp nhau

Cột bên trái của mỗi dự án có nút **"▶ Làm tự động đến hết"**. Bên dưới nút là danh sách việc máy sẽ làm, theo thứ tự
(ví dụ: lồng tiếng 2 cảnh, cập nhật cảnh giấy, render, ghép lại phim). Bấm một lần là máy làm lần lượt từng việc tới khi
có phim, không cần chờ từng bước xong rồi bấm tiếp. Việc chạy trên máy chủ, nên đóng trang vẫn chạy; bấm **Dừng** thì
những gì đã xong được giữ lại. Trong lúc chạy, các nút khác tạm khoá để hai việc không giẫm lên nhau.

Bạn vẫn sửa tay từng bước như trước. Mỗi thứ máy làm ra đều nhớ nó được làm từ gì: bản đọc nhớ lời và giọng, cảnh giấy
nhớ nội dung từng cảnh và mốc thời gian, clip nhớ thời lượng, phim nhớ đúng những clip và bản đọc nó dùng. Nên khi bạn
sửa một bước, các bước sau tự hiện dấu **!** kèm lý do (đổi giọng, cần cập nhật, bản cũ):

- Sửa lời kể: cảnh đó cần đọc lại; đổi giọng: mọi cảnh cần đọc lại.
- Sửa "Người xem thấy gì", chuyển động, thêm hay xoá cảnh, hay đọc lại làm thời lượng đổi: bước Tạo hình ghi rõ cảnh
  nào đã đổi và có nút **"Cập nhật cảnh giấy theo kịch bản"**. Gửi "Yêu cầu chỉnh sửa" thì những thay đổi này cũng
  được gửi kèm cho đạo diễn, không bị quên.
- Hình hoặc tiếng mới hơn phim: bước Ghép phim báo "Phim đang là bản cũ".

Sửa xong, bấm "Làm tự động đến hết" là máy chỉ làm lại đúng những phần đã cũ, rồi ghép lại phim.

## Câu mở phim và gói đăng bài

- **Năm câu mở.** Khi viết kịch bản, đạo diễn viết năm câu mở khác kiểu nhau cho cảnh 1 (một câu thoại, một nghịch lý,
  một hình ảnh lạ, một câu hỏi, điều nhân vật sắp mất) rồi chọn một. Bốn câu còn lại nằm ngay dưới lời kể cảnh 1 ở
  bước Kịch bản: bấm là đổi câu mở. Mỗi câu có ghi chú nếu quá dài, mở bằng lời chào, dùng từ chung chung hay tự trả lời.
- **Gói đăng bài** ở bước Ghép phim: bấm "Đạo diễn gợi ý tiêu đề và ảnh bìa" để nhận ba cặp tiêu đề + chữ ảnh bìa tốt
  nhất trong mười cặp đạo diễn nghĩ ra, hoặc tự gõ. Bộ soát chấm ngay khi gõ: tiêu đề bị cắt ở đâu trên máy tính (60 ký
  tự) và điện thoại (40), có con số hay tên nhân vật không, có từ sáo rỗng không, chữ ảnh bìa có lặp lại tiêu đề hay
  dài quá ba từ không. Đây là quy tắc kinh nghiệm để xem lại, không đoán được lượt xem. Ứng dụng không tự đăng: bạn
  chép tiêu đề và mô tả rồi tự đăng.

Hai ý này mượn từ bộ skill `youtube-agent-skill` (MIT) và viết lại cho tiếng Việt và cho phim kể chuyện.

## Phim phải có cái kết, và sổ bài học của đạo diễn

- **Cái kết.** Khi viết kịch bản, đạo diễn buộc phải kết trọn vẹn, không kết lửng: cảnh cuối nói rõ kết cục, nhắc lại
  hình ảnh mở đầu với nghĩa mới, câu cuối tự nó đủ nghĩa. Khi dựng, cảnh cuối phải dừng máy quay ở một hình khép lại,
  nhân vật chính to và rõ giữa khung.
- **Sổ bài học** nằm ở `server/lessons.md`: mỗi dòng là một lỗi hình từng phải dựng lại (vật che ống kính, cận cảnh
  rối, vòng đánh dấu chồng nhau, nhân vật che mặt nhau, hơi khói vắt qua mặt, tàu xe đứng yên, hình kết bé ở góc…).
  Mọi lần dựng và mọi lần chỉnh sửa đều được giao kèm danh sách này, và đạo diễn phải xem ảnh đầu, giữa, cuối của
  từng cảnh để đối chiếu. Gặp lỗi mới thì thêm một dòng bắt đầu bằng `- ` vào file đó (viết tiếng Việt hay tiếng Anh
  đều được), lần dựng sau sẽ tránh.

## Làm phim dài hơn

Thời lượng phim = tổng độ dài lời kể. Muốn phim dài hơn thì chọn thời lượng lớn hơn ở bước Kịch bản rồi bấm "Viết lại
kịch bản": 1 phút ≈ 7 cảnh ≈ 210 từ, 2 phút ≈ 13 cảnh, 3 phút ≈ 20 cảnh. Cũng có thể tự thêm cảnh (tối đa 30).
Đúng lời khuyên trong hướng dẫn, phim dài được làm theo từng đoạn ngắn rồi nối lại: Papercraft dựng từng đợt vài
cảnh trong cùng một thế giới, Giấy bồi vẽ từng cảnh với cùng một seed và cùng mô tả nhân vật.

## Đạo diễn là ai

Trong Cài đặt chọn một trong ba:

- **Claude Code trên máy** (mặc định, đúng như hướng dẫn). Bắt buộc cho việc dựng cảnh Papercraft.
- **API miễn phí** chuẩn OpenAI (Groq, Gemini, OpenRouter…): chỉ dùng cho gợi ý ý tưởng và viết kịch bản.
- **Tự viết**: không dùng AI, có sẵn mẫu gợi ý và kho truyện dân gian.

## Thư mục

```
server/      máy chủ FastAPI (đạo diễn, dây chuyền, xu hướng)
web/         giao diện (HTML/CSS/JS thuần, không cần build)
workflows/   hai workflow ComfyUI định dạng API: sửa tên file mô hình cho khớp máy bạn
tests/       bộ kiểm thử tự động (xem bên dưới)
vendor/      mã nguồn papercraft và VieNeu-TTS (hai repo trong hướng dẫn)
.claude/skills/papercraft   skill papercraft đã cài
data/        cài đặt và mọi dự án phim của bạn (data/projects/<mã>/out/ chứa phim đã xuất)
```

## Kiểm thử

```
.venv\Scripts\python -m pytest              (khoảng 6 phút)
.venv\Scripts\python -m pytest --runslow    (thêm bài chạy VieNeu-TTS thật và render Chrome thật)
```

Bộ kiểm thử làm việc trong `data/_pytest`, không đụng tới phim của bạn và không dùng hạn mức Claude. Nó gồm: kho dự
án và hàng đợi việc; kế hoạch thời lượng, dàn ý và kịch bản (đạo diễn được thay bằng câu trả lời mẫu); đạo diễn API
miễn phí (máy chủ giả chuẩn OpenAI); phụ đề theo từng câu, `.srt` / `.vtt` / ASS; ghép phim bằng ffmpeg thật ở cả ba
khung hình, phim 22 cảnh, cảnh không lời, nhạc nền, clip ngắn hơn lời kể; cách Giấy bồi với một **ComfyUI giả** nói
đúng giao thức (vẽ ảnh, làm chuyển động, thiếu node, thiếu mô hình, lỗi khi chạy, bấm Dừng); cách Papercraft với trình
dựng giả (một đợt, nhiều đợt, dựng tiếp, yêu cầu chỉnh sửa, lệnh render); và giao diện chạy trong Chrome thật.

## Lưu ý

- Nhạc nền: chỉ dùng nhạc bạn có quyền sử dụng. Muốn dùng âm thanh đang hot thì thêm ngay trong app khi đăng.
- API key lưu trong `data/settings.json` trên máy bạn, không gửi đi đâu ngoài nhà cung cấp bạn chọn.
- Phong cách Giấy bồi vẽ tay chưa được chạy với FLUX và Wan2.2 thật trên máy này vì máy chỉ có GPU 2 GB. Phần giao
  tiếp với ComfyUI đã được kiểm thử bằng máy chủ giả; hai workflow trong `workflows/` viết theo mẫu chính thức của
  ComfyUI và có bước kiểm tra báo rõ node hoặc file mô hình còn thiếu trước khi chạy.
