"""WhatsApp Scheduler - schedule text, reminder and image messages with PyWhatKit.

Features:
  * Schedule text messages, reminders (with daily / weekly repeat) and images
  * Send to one number, many numbers (typed or loaded from a file) or a group
  * Jobs are saved in a JSON file, so they survive restarts
  * The result for every recipient is stored (sent / failed)
  * Test mode (dry run) prints what would be sent without opening WhatsApp

PyWhatKit can only schedule an hour and a minute for the current day, so this
program keeps its own scheduler: it checks the saved jobs every few seconds and
sends each message with PyWhatKit's "instant" functions when its date and time
arrive.
"""

import argparse
import json
import os
import re
import time
from datetime import datetime, timedelta

JOBS_FILE = "scheduled_messages.json"
DATETIME_FORMAT = "%Y-%m-%d %H:%M"
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp")
REPEAT_OPTIONS = ("none", "daily", "weekly")

MAX_MESSAGE_LENGTH = 1000     # messages travel inside a URL, so keep them short
MAX_RECIPIENTS_PER_JOB = 50   # protects the account from being flagged as spam
DELAY_BETWEEN_MESSAGES = 20   # seconds to wait between two recipients
PAGE_LOAD_WAIT = 20           # seconds PyWhatKit waits for WhatsApp Web to load
CHECK_INTERVAL = 20           # seconds between two scheduler checks


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------

def load_jobs(path=JOBS_FILE):
    """Load the saved jobs. Return an empty list if the file does not exist."""
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as file:
            return json.load(file)
    except json.JSONDecodeError:
        # Keep the broken file as a backup so the user's data is never overwritten
        os.replace(path, path + ".bak")
        print(f"Warning: the jobs file was corrupted. Saved a copy as {path}.bak")
        return []


def save_jobs(jobs, path=JOBS_FILE):
    """Save the jobs (write to a temp file first to avoid losing data)."""
    temp_path = path + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as file:
        # ensure_ascii=False keeps Arabic messages readable inside the file
        json.dump(jobs, file, indent=2, ensure_ascii=False)
    os.replace(temp_path, path)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def normalize_phone(phone):
    """Remove spaces, dashes and brackets, then require +countrycode and 8-15 digits."""
    cleaned = re.sub(r"[\s\-()]", "", phone.strip())
    if not re.fullmatch(r"\+\d{8,15}", cleaned):
        raise ValueError(
            f"Invalid phone number '{phone.strip()}'. "
            "Use the international format, e.g. +201012345678."
        )
    return cleaned


def parse_recipients(text):
    """Turn text with phone numbers (separated by commas or new lines) into a clean list.

    Blank lines and lines starting with # are ignored, duplicates are removed.
    """
    numbers = []
    invalid = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        for part in re.split(r"[,;]", line):
            if not part.strip():
                continue
            try:
                number = normalize_phone(part)
            except ValueError:
                invalid.append(part.strip())
                continue
            if number not in numbers:  # remove duplicates, keep the order
                numbers.append(number)

    if invalid:
        raise ValueError("Invalid phone number(s): " + ", ".join(invalid))
    if not numbers:
        raise ValueError("No phone numbers were provided.")
    if len(numbers) > MAX_RECIPIENTS_PER_JOB:
        raise ValueError(
            f"Too many recipients ({len(numbers)}). "
            f"The limit is {MAX_RECIPIENTS_PER_JOB} per message."
        )
    return numbers


def load_recipients_file(path):
    """Read phone numbers from a text file (one per line or comma separated)."""
    path = path.strip().strip('"')  # Windows "Copy as path" adds quotes
    if not os.path.isfile(path):
        raise ValueError(f"File not found: {path}")
    # utf-8-sig also handles files saved by Windows Notepad
    with open(path, "r", encoding="utf-8-sig") as file:
        return parse_recipients(file.read())


def parse_group_id(text):
    """Accept a group invite link or its code and return the code."""
    text = text.strip()
    if "chat.whatsapp.com/" in text:
        text = text.split("chat.whatsapp.com/")[1]
    text = text.split("?")[0].strip("/")
    if not re.fullmatch(r"[A-Za-z0-9]{10,40}", text):
        raise ValueError("Invalid group. Paste the group invite link or its code.")
    return text


def validate_text(text, required=False):
    """Check the message length (and that it is not empty when required)."""
    text = text.strip()
    if required and not text:
        raise ValueError("Message cannot be empty.")
    if len(text) > MAX_MESSAGE_LENGTH:
        raise ValueError(
            f"Message is too long ({len(text)} characters). "
            f"The limit is {MAX_MESSAGE_LENGTH}."
        )
    return text


def validate_image_path(path):
    """The image must exist and have a supported extension."""
    path = path.strip().strip('"')
    if not os.path.isfile(path):
        raise ValueError(f"Image not found: {path}")
    if not path.lower().endswith(IMAGE_EXTENSIONS):
        raise ValueError("Only images are supported: " + ", ".join(IMAGE_EXTENSIONS))
    return os.path.abspath(path)


def parse_send_time(text, now=None):
    """Convert 'YYYY-MM-DD HH:MM' to a datetime that is in the future."""
    now = now or datetime.now()
    try:
        send_at = datetime.strptime(text.strip(), DATETIME_FORMAT)
    except ValueError:
        raise ValueError("Invalid date/time. Use YYYY-MM-DD HH:MM, e.g. 2026-12-08 09:30.")
    if send_at <= now:
        raise ValueError("The send time must be in the future.")
    return send_at


# ---------------------------------------------------------------------------
# Core job logic
# ---------------------------------------------------------------------------

def next_job_id(jobs):
    """Return the next free job number."""
    return max((job["id"] for job in jobs), default=0) + 1


def create_job(jobs, kind, target_type, targets, message, send_at,
               image_path="", repeat="none"):
    """Validate the details and add a new pending job to the list."""
    if kind not in ("text", "image"):
        raise ValueError("Message type must be 'text' or 'image'.")
    if target_type not in ("numbers", "group"):
        raise ValueError("Target type must be 'numbers' or 'group'.")
    if repeat not in REPEAT_OPTIONS:
        raise ValueError("Repeat must be one of: " + ", ".join(REPEAT_OPTIONS))
    if not targets:
        raise ValueError("There must be at least one recipient.")
    if len(targets) > MAX_RECIPIENTS_PER_JOB:
        raise ValueError(f"Too many recipients. The limit is {MAX_RECIPIENTS_PER_JOB}.")
    if kind == "image" and not image_path:
        raise ValueError("An image path is required for image messages.")

    message = validate_text(message, required=(kind == "text"))

    job = {
        "id": next_job_id(jobs),
        "kind": kind,
        "target_type": target_type,
        "targets": list(targets),
        "message": message,
        "image_path": image_path,
        "send_at": send_at.strftime(DATETIME_FORMAT),
        "repeat": repeat,
        "status": "pending",
        "last_status": "",
        "results": {},
    }
    jobs.append(job)
    return job


def cancel_job(jobs, job_id):
    """Cancel a pending job. Jobs that already ran cannot be cancelled."""
    for job in jobs:
        if job["id"] == job_id:
            if job["status"] != "pending":
                raise ValueError(f"Message #{job_id} is already {job['status']}.")
            job["status"] = "cancelled"
            return job
    raise ValueError(f"Message #{job_id} was not found.")


def due_jobs(jobs, now):
    """Return the pending jobs whose send time has arrived."""
    return [
        job for job in jobs
        if job["status"] == "pending"
        and datetime.strptime(job["send_at"], DATETIME_FORMAT) <= now
    ]


def reschedule(job, now):
    """Move a repeating job to its next future time and make it pending again."""
    step = timedelta(days=1 if job["repeat"] == "daily" else 7)
    next_time = datetime.strptime(job["send_at"], DATETIME_FORMAT)
    while next_time <= now:  # skips any occurrences missed while the program was closed
        next_time += step
    job["send_at"] = next_time.strftime(DATETIME_FORMAT)
    job["status"] = "pending"


def send_to_target(job, target, dry_run=False):
    """Send the job's message to one recipient. Raises an error if it fails."""
    if dry_run:
        kind = "image" if job["kind"] == "image" else "text"
        print(f"      [test mode] would send {kind} to {target}: {job['message'][:40]}")
        return

    try:
        # Imported here so everything else works even if PyWhatKit is missing
        import pywhatkit
    except ImportError:
        raise RuntimeError("PyWhatKit is not installed. Run: pip install pywhatkit")

    options = {"wait_time": PAGE_LOAD_WAIT, "tab_close": True, "close_time": 3}
    if job["kind"] == "image":
        # Works for both a phone number and a group code
        pywhatkit.sendwhats_image(target, job["image_path"], job["message"], **options)
    elif job["target_type"] == "group":
        pywhatkit.sendwhatmsg_to_group_instantly(target, job["message"], **options)
    else:
        pywhatkit.sendwhatmsg_instantly(target, job["message"], **options)


def run_job(job, dry_run=False):
    """Send a job to all of its recipients, one by one, and store the results."""
    results = {}
    targets = job["targets"]

    for index, target in enumerate(targets):
        try:
            send_to_target(job, target, dry_run)
            results[target] = "sent"
        except Exception as error:  # PyWhatKit can raise many kinds of errors
            results[target] = f"failed: {error}"
        print(f"    {target}: {results[target]}")

        is_last = index == len(targets) - 1
        if not is_last and not dry_run:
            time.sleep(DELAY_BETWEEN_MESSAGES)  # avoid sending too fast

    sent_count = sum(1 for result in results.values() if result == "sent")
    if sent_count == len(results):
        status = "sent"
    elif sent_count == 0:
        status = "failed"
    else:
        status = "partial"

    job["results"] = results
    job["last_status"] = status
    if job["repeat"] == "none":
        job["status"] = status
    else:
        reschedule(job, datetime.now())
    return status


def run_scheduler(dry_run=False):
    """Keep checking the saved jobs and send each one when its time arrives."""
    print("Scheduler started. Keep this window open. Press Ctrl+C to stop.")
    if dry_run:
        print("Test mode is ON: nothing is sent and nothing is saved.")

    jobs = load_jobs()
    try:
        while True:
            if not dry_run:
                jobs = load_jobs()  # pick up jobs added or cancelled meanwhile

            now = datetime.now()
            for job in due_jobs(jobs, now):
                print(f"\n[{now:%H:%M:%S}] Sending message #{job['id']} ...")
                status = run_job(job, dry_run)
                if not dry_run:
                    save_jobs(jobs)
                print(f"  Result: {status}")

            if not any(job["status"] == "pending" for job in jobs):
                print("No pending messages left. Scheduler finished.")
                return
            time.sleep(CHECK_INTERVAL)
    except KeyboardInterrupt:
        print("\nScheduler stopped.")


# ---------------------------------------------------------------------------
# Command-line interface
# ---------------------------------------------------------------------------

def describe_targets(job):
    """Short text describing who receives the message."""
    if job["target_type"] == "group":
        return f"group {job['targets'][0]}"
    if len(job["targets"]) == 1:
        return job["targets"][0]
    return f"{len(job['targets'])} numbers"


def print_job(job):
    """Print one job in a readable format."""
    repeat = "" if job["repeat"] == "none" else f", repeats {job['repeat']}"
    last = f" (last run: {job['last_status']})" if job.get("last_status") and job["repeat"] != "none" else ""
    print(f"#{job['id']} [{job['status']}] {job['send_at']}{repeat}{last}")
    print(f"    To     : {describe_targets(job)}")
    print(f"    Type   : {job['kind']}")
    message = job["message"]
    preview = message if len(message) <= 50 else message[:47] + "..."
    print(f"    Message: {preview or '-'}")
    for target, result in job.get("results", {}).items():
        if result != "sent":
            print(f"    {target}: {result}")
    print("    " + "-" * 30)


def ask_until_valid(prompt, parser):
    """Keep asking until the parser accepts the input."""
    while True:
        value = input(prompt).strip()
        try:
            return parser(value)
        except ValueError as error:
            print("Error:", error)


def ask_choice(title, options):
    """Show numbered options and return the key the user chose."""
    print(f"\n{title}")
    for key, label in options.items():
        print(f"  {key}) {label}")
    while True:
        choice = input("Choose: ").strip()
        if choice in options:
            return choice
        print("Error: Please choose one of:", ", ".join(options))


def collect_job_details(send_now):
    """Ask the user for everything a job needs. Return None if they cancel."""
    kind_choice = ask_choice("Message type", {
        "1": "Text message / reminder",
        "2": "Image (with an optional caption)",
    })
    kind = "image" if kind_choice == "2" else "text"

    target_choice = ask_choice("Send to", {
        "1": "One phone number",
        "2": "Several phone numbers (typed here)",
        "3": "Phone numbers from a text file",
        "4": "A WhatsApp group",
    })
    target_type = "numbers"
    if target_choice == "1":
        targets = ask_until_valid("Phone (e.g. +201012345678): ",
                                  lambda value: [normalize_phone(value)])
    elif target_choice == "2":
        targets = ask_until_valid("Phones separated by commas: ", parse_recipients)
    elif target_choice == "3":
        targets = ask_until_valid("File path (one number per line): ", load_recipients_file)
    else:
        target_type = "group"
        targets = ask_until_valid("Group invite link or code: ",
                                  lambda value: [parse_group_id(value)])

    image_path = ""
    if kind == "image":
        image_path = ask_until_valid("Image path: ", validate_image_path)
        message = ask_until_valid("Caption (optional): ", validate_text)
    else:
        message = ask_until_valid("Message: ",
                                  lambda value: validate_text(value, required=True))

    repeat = "none"
    if send_now:
        send_at = datetime.now()
    else:
        example = (datetime.now() + timedelta(hours=1)).strftime(DATETIME_FORMAT)
        send_at = ask_until_valid(f"Send at (YYYY-MM-DD HH:MM, e.g. {example}): ",
                                  parse_send_time)
        repeat_choice = ask_choice("Repeat", {
            "1": "Do not repeat",
            "2": "Every day",
            "3": "Every week",
        })
        repeat = {"1": "none", "2": "daily", "3": "weekly"}[repeat_choice]

    print("\nSummary")
    print(f"  Type   : {kind}")
    print(f"  To     : {describe_targets({'target_type': target_type, 'targets': targets})}")
    print(f"  Message: {message or '-'}")
    if image_path:
        print(f"  Image  : {image_path}")
    print(f"  When   : {'now' if send_now else send_at.strftime(DATETIME_FORMAT)}"
          f"{'' if repeat == 'none' else ', repeats ' + repeat}")
    if input("Confirm? (y/n): ").strip().lower() != "y":
        return None

    return {
        "kind": kind,
        "target_type": target_type,
        "targets": targets,
        "message": message,
        "send_at": send_at,
        "image_path": image_path,
        "repeat": repeat,
    }


def schedule_flow(jobs):
    """Menu option: schedule a message for a future time."""
    print("\n--- Schedule a message ---")
    details = collect_job_details(send_now=False)
    if details is None:
        print("Cancelled.")
        return
    try:
        job = create_job(jobs, **details)
    except ValueError as error:
        print("Error:", error)
        return
    save_jobs(jobs)
    print(f"Message #{job['id']} scheduled for {job['send_at']}.")
    print("Start the scheduler (option 5) and keep it running until that time.")


def send_now_flow(jobs, dry_run):
    """Menu option: send a message immediately."""
    print("\n--- Send a message now ---")
    print("Make sure WhatsApp Web is logged in, in your default browser.")
    details = collect_job_details(send_now=True)
    if details is None:
        print("Cancelled.")
        return
    try:
        job = create_job(jobs, **details)
    except ValueError as error:
        print("Error:", error)
        return

    status = run_job(job, dry_run)
    if dry_run:
        jobs.remove(job)  # test mode never keeps anything
        print("Test mode: nothing was saved.")
    else:
        save_jobs(jobs)
    print(f"Result: {status}")


def view_flow(jobs):
    """Menu option: show all saved messages."""
    if not jobs:
        print("\nNo messages yet.")
        return
    print(f"\n{len(jobs)} message(s):")
    for job in jobs:
        print_job(job)


def cancel_flow(jobs):
    """Menu option: cancel a pending message."""
    pending = [job for job in jobs if job["status"] == "pending"]
    if not pending:
        print("\nThere are no pending messages.")
        return
    for job in pending:
        print_job(job)
    text = input("Number of the message to cancel: ").strip()
    if not text.isdigit():
        print("Error: Please type a number.")
        return
    try:
        cancel_job(jobs, int(text))
    except ValueError as error:
        print("Error:", error)
        return
    save_jobs(jobs)
    print(f"Message #{text} cancelled.")


def main():
    parser = argparse.ArgumentParser(description="Schedule WhatsApp messages with PyWhatKit.")
    parser.add_argument("--run", action="store_true",
                        help="start the scheduler directly (no menu)")
    parser.add_argument("--dry-run", action="store_true",
                        help="test mode: print messages instead of sending them")
    args = parser.parse_args()

    if args.run:
        run_scheduler(args.dry_run)
        return

    dry_run = args.dry_run
    jobs = load_jobs()
    print("=== WhatsApp Scheduler ===")

    while True:
        print("\n1) Schedule a message")
        print("2) Send a message now")
        print("3) View messages")
        print("4) Cancel a scheduled message")
        print("5) Start the scheduler")
        print(f"6) Test mode (currently {'ON' if dry_run else 'OFF'}) - press to switch")
        print("7) Exit")

        choice = input("Choose an option (1-7): ").strip()

        if choice == "1":
            schedule_flow(jobs)
        elif choice == "2":
            send_now_flow(jobs, dry_run)
        elif choice == "3":
            view_flow(jobs)
        elif choice == "4":
            cancel_flow(jobs)
        elif choice == "5":
            run_scheduler(dry_run)
            jobs = load_jobs()  # the scheduler may have changed the saved jobs
        elif choice == "6":
            dry_run = not dry_run
            print(f"Test mode is now {'ON' if dry_run else 'OFF'}.")
        elif choice == "7":
            print("Goodbye!")
            break
        else:
            print("Error: Please choose a number from 1 to 7.")


if __name__ == "__main__":
    main()
