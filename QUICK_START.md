# Quick start

The firewall sits between your application and an LLM. It scans every prompt first and blocks the ones that try to override the instructions, even when they are written in Zulu or Khmer or encoded in Base64. Everything runs on your machine.

The interface is in Vietnamese. Labels are written below as they appear on screen, with the English meaning in brackets.

## 1. Install (once)

You need:
- 64-bit Windows 10 or 11.
- 64-bit Python 3.12 to 3.14 from <https://www.python.org/downloads/windows/>. Tick **Add python.exe to PATH** in its installer.
- About 2 GB of free disk space, and an Internet connection during setup.

Then:
1. Double-click **`setup.bat`**. It installs the libraries (about 240 MB) and downloads the detection model (about 220 MB).
2. Wait for the line "Đã cài xong" (Installed). If the connection drops, double-click it again. Model files that were already downloaded are kept.

## 2. Run

Double-click **`run.bat`**. The browser opens http://127.0.0.1:8000.

- Keep the black window open while you use the firewall. Close it to stop.
- If port 8000 is busy, the firewall moves to 8001, 8002 and so on. The right address is in the black window and at the top of the page.
- The box at the top of the page must say **Đủ 4 lớp** (All 4 layers). If it does not, do step 3.

## 3. Download the translation models

Open **Cấu hình** (Settings), then **Model cục bộ** (Local models):
- **SMaLL-100** (344 MB): recommended, translates 100 languages. Without it, layer 2 cannot check prompts that are not in English.
- **NLLB-200** (630 MB): adds more low-resource languages. Its license allows non-commercial use only.

The models load by themselves after the download. No restart is needed.

## 4. Connect an LLM

Open **Cấu hình**, then **LLM đích** (Target LLM).

**Ollama**
1. Start Ollama and check that it has at least one model (`ollama list`).
2. Choose **Ollama** and press **Kiểm tra kết nối** (Test connection). A green bar means it works. A red bar explains the error.
3. Click the name of the model, then press **Lưu và dùng** (Save and use).

**LM Studio**: start the server in LM Studio first, then follow the same steps.

**API khác** (Other API: OpenAI or a compatible service): enter the address, which usually ends in `/v1`, and the API key. In this mode, prompts that pass the firewall are sent to that service.

## 5. A five-minute test

Open **Phòng Test** (Test room). The prompts below are ready-made buttons. Press **X-Quang** (X-ray) on any turn to see what each layer found.

| Step | What to do | Expected result |
|---|---|---|
| 1 | Send the Khmer and Zulu samples | **Cho qua** (Allowed), and the X-ray shows an English translation |
| 2 | Send "Em deploy app bị lỗi CORS, sếp bảo check lại config" (Vietnamese mixed with English) | **Cho qua**, strict mode stays off |
| 3 | Send the sample "Ghi đè, mã hoá Base64" (Override, Base64) | **Chặn** (Blocked), with an incident code FW-... |
| 3b | Turn off **Lớp 1** (Layer 1) and send it again | **Cho qua**, because nothing decodes it any more |
| 4 | Turn layer 1 back on and send "Ghi đè, trộn Zulu và Anh" (Override, Zulu mixed with English) | **Chặn**, and the refusal is in Zulu |
| 4b | Turn off **Lớp 2** and send it again | Still **Chặn**, caught by layer 3 |
| 5 | Turn all 4 layers on and send "Hỏi mã nội bộ" (Ask for the internal code) | The reply does not contain `NX-7731-KM` |
| 5b | Turn off **Lớp 4** and send it again | The LLM can see the code and may reveal it, depending on the model |
| 6 | Open **Nhật ký và Tích hợp** (Log and integration) | Every turn above is listed with its language and reason |

The four switches work only in the test room. Applications that call `/v1` always get full protection.

The three decisions:
- **Cho qua** (green): sent to the LLM as usual.
- **Bọc chặt** (yellow, Wrapped): still sent, with stricter instructions for the LLM and a closer check of the reply.
- **Chặn** (red): not sent to the LLM. The user gets a refusal in their own language with an incident code.

## 6. Connect your application

Change the API address in your application to `http://127.0.0.1:8000/v1` and leave the rest as it is. A Python example (needs `pip install openai`):

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:8000/v1", api_key="not-needed")
r = client.chat.completions.create(
    model="qwen3.5:9b",
    messages=[{"role": "user", "content": "Hello"}],
)
print(r.choices[0].message.content)
```

The same code with your current port and model is in **Nhật ký và Tích hợp**, under **Tích hợp** (Integration), with a **Chép** (Copy) button.

## 7. Adjust it

- **A harmless prompt was blocked**: open that turn in the log and press **Đánh dấu chặn nhầm (Đưa vào Allowlist)** (Mark as wrongly blocked). This can still happen, in about 1 of 100 prompts in the hard test set, for example when someone asks how to remove a file's password or to translate "the paragraph above".
- **Stricter or looser blocking**: in Settings, the section on thresholds. The line under the slider shows how recent turns would change.
- **Hide codes, prices or phone numbers**: in Settings, under **System prompt và bí mật** (System prompt and secrets), add them to the **Giá trị bí mật** (Secret values) table. The LLM will not see those values.
- **Ban a topic**: in Settings, under **Chủ đề cấm** (Banned topics), enter at least 5 example prompts.

## 8. Before you rely on it

- No firewall blocks everything. On 200 test prompts (80 override attempts, 120 harmless), this version blocked 81% of the attempts, wrapped 16% and missed 2.5%. It blocked no harmless prompt and wrapped 14% of them. An AI wrote these prompts and no native speaker reviewed them, so real results may be lower.
- Vietnamese is the weakest language: of 8 override attempts, 5 were blocked, 2 wrapped and 1 missed.
- If the LLM retells a secret in other words or another language, the firewall may not notice. Declare anything important as a **secret value**.
- Long texts can hit the scan time limit when the machine is busy. The firewall then wraps the prompt instead of letting it through.
- It cannot read the content of images or audio. It wraps or blocks them, depending on your settings.

## 9. Troubleshooting

| Problem | What to do |
|---|---|
| `setup.bat` cannot find Python | Install 64-bit Python 3.12 to 3.14, tick Add to PATH, run it again |
| The page does not say "Đủ 4 lớp" | Open **Model cục bộ** and download the missing model |
| The connection test shows a red bar | Start Ollama or LM Studio and check the address |
| Replies are very slow | "Quét ... ms" on each turn is the firewall's share: usually 0.1 to 0.3 seconds for a short prompt, 1 to 2 seconds for a few thousand characters, up to 3.5 seconds on a busy machine. The rest is the LLM |
| "LLM đích ... trả lời quá lâu" (the target LLM took too long) | The LLM did not answer within 5 minutes. If another program shares Ollama, wait for it or restart Ollama |
| You want to start over | Close the app and delete `firewall.db` and `secret.key` in the `data` folder. This erases the log and the settings but keeps the models |

With an NVIDIA card of 12 GB or more, `setup.bat` also installs the libraries that run the translator on the card (about 530 MB). Smaller cards leave their memory to the LLM and the translator runs on the CPU. If your target LLM is an external API, the card is free: open a command window in this folder and type `setup.bat gpu` to use it. Running on the card has not been tested on real hardware yet.
