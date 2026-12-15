Pathfinder rules - the desktop app (the window)

Start it: double-click "Pathfinder rules.bat" (or make a desktop shortcut to it).

Everything the app needs is in this folder:
  pf_window.py              the window (Tkinter): game list, tabs, connection status
  pf_window_chat.py         one tab: the chat on the left, the token line, the rules list beside it
  pf_window_rules.py        the right side: the rules the answers used, once each, and the text of the one clicked
  pf_ask.py                 talks to the server's shared app service (tries each address in turn)
  Pathfinder rules.bat      starts the window with the installed Python (pyw -3), no console window
  app_settings.json         PRIVATE: the server addresses and the access key (not in the repository)
  app_settings.example.json the same layout with placeholders: copy it to app_settings.json and fill it in

It needs only Python 3 with its own libraries (Tkinter included). The search, the database and the language
model all run on the server; nothing heavy runs on this machine.

In the project, code\app\ is the master copy (for GitHub). The installed app is a copy of it plus the private
app_settings.json; a new version replaces the program files and never touches app_settings.json.
