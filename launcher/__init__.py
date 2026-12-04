"""The daily-use launcher (O49 → D61): a tray app that keeps the voice loop running.

`python -m launcher` (or the JARVIS shortcut, which runs it under pythonw): starts the fast
model's llama-server, then the voice loop as a child process on the best connected audio
profile; restarts it after a crash, a sleep/wake or a device change; logs every start, stop and
restart to <data_dir>/logs/launcher-YYYYMMDD.log; and posts the daily summary in the evening.
"""
