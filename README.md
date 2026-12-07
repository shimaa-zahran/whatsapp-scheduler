# WhatsApp Scheduler

A command-line tool that schedules WhatsApp messages with **PyWhatKit**.
You can schedule text messages, reminders, and images for a future date and time,
and send them to one contact, many contacts, or a WhatsApp group.

## Features

- Schedule **text messages**, **reminders** (repeat daily or weekly), and **images** with a caption
- Send to one number, several numbers, numbers loaded from a file, or a group
- Choose any future **date and time** (PyWhatKit alone only supports today)
- Messages are saved in `scheduled_messages.json`, so they survive restarts
- Delivery report for each recipient (`sent` / `failed`)
- **Test mode** that prints what would be sent without opening WhatsApp
- Input validation (phone format, image file, future time, message length)
- Safety limits: delay between messages and a maximum number of recipients

## Requirements

- Python 3.8 or later
- Google Chrome (or your default browser) with **WhatsApp Web logged in**
- PyWhatKit

```bash
pip install -r requirements.txt
```

## How to Run

```bash
git clone https://github.com/shimaa-zahran/whatsapp-scheduler.git
cd whatsapp-scheduler
python whatsapp_scheduler.py
```

## Menu

```
1) Schedule a message
2) Send a message now
3) View messages
4) Cancel a scheduled message
5) Start the scheduler
6) Test mode (currently OFF) - press to switch
7) Exit
```

### Typical usage

1. Choose **1** and enter the type, recipients, message, date/time, and repeat option.
2. Choose **5** to start the scheduler and **keep the window open**. Messages are sent when their time arrives.
3. Choose **3** to see the status and the result for each recipient.

You can also start the scheduler directly:

```bash
python whatsapp_scheduler.py --run
python whatsapp_scheduler.py --dry-run     # test mode
```

## Input Formats

| Input | Format |
| --- | --- |
| Phone number | International format, e.g. `+201012345678` |
| Several numbers | Separated by commas, e.g. `+201012345678, +201198765432` |
| Numbers file | A text file with one number per line (lines starting with `#` are ignored) |
| Group | The group invite link or its code |
| Date and time | `YYYY-MM-DD HH:MM`, e.g. `2026-12-08 09:30` |
| Image | `.png`, `.jpg`, `.jpeg`, `.gif`, or `.webp` |

## How It Works

PyWhatKit opens WhatsApp Web in the browser, waits for it to load, and presses Send.
Because it only accepts an hour and minute for the same day, this project adds its own scheduler:

1. Jobs are stored in a JSON file with their exact date and time.
2. The scheduler checks the file every few seconds.
3. When a job is due, it sends the message to each recipient (with a delay between them) and saves the result.
4. Repeating jobs are moved to their next date automatically.

| Function | Purpose |
| --- | --- |
| `create_job` / `cancel_job` | Add or cancel a scheduled message |
| `run_job` | Send one job to all of its recipients |
| `run_scheduler` | Send jobs when their time arrives |
| `parse_recipients`, `parse_group_id`, ... | Input validation |
| `load_jobs` / `save_jobs` | Safe JSON storage |

## Important Notes

- The computer must be **on**, awake, and the scheduler window **open** at the send time.
- Do not use the keyboard or mouse while a message is being sent. PyWhatKit controls them.
- **Sent** means the message was submitted through WhatsApp Web. WhatsApp does not report delivery back to PyWhatKit.
- Do not send unwanted bulk messages. WhatsApp can ban accounts that spam. Only message people who agreed to receive them.
- Do not upload `scheduled_messages.json` to GitHub. It contains phone numbers.

## Project Structure

```
whatsapp-scheduler/
├── whatsapp_scheduler.py
├── requirements.txt
└── README.md
```

## Author

Shimaa Zahran

Created as part of the Pynexia Python Programming internship.
