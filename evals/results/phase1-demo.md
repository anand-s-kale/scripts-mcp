# Phase 1 MCP Round-Trip Demo

- `save_script`: `{"id":"excel/make-an-excel-report-with-header-row","status":"inbox","reason":"Saved new script as excel/make-an-excel-report-with-header-row (inbox).","findings":[]}`
- `report(worked=True)`: `{"ok":true,"id":"excel/make-an-excel-report-with-header-row","trust":"trusted"}`
- `find_script('make an Excel report')`: `{"hits":[{"id":"excel/make-an-excel-report-with-header-row","title":"Make an Excel report with header row","language":"python","description":"Writes rows from JSON/CSV to .xlsx with bold header, auto column width, freeze pane.","usage":"python script.py --data in.json --out out.xlsx --sheet Report","params":["--data","--out","--sheet"],"deps":["openpyxl"],"trust":"trusted","success_rate":1.0,"score":0.562,"lines":63}],"hint":"Use copy_script(id, dest_dir) then edit; do not retype the code."}`
- `copy_script`: `{"path":"<TEMP_DIR>\\user_project\\script.py","usage":"python script.py --data in.json --out out.xlsx --sheet Report","deps":["openpyxl"],"next":"Edit only what differs, then run it."}`
