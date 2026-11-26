## Scripts library (scripts MCP)
- Before writing any new script or one-off automation (Python, PowerShell, JS, shell), call `find_script` with a one-line description of the task.
- If a hit fits: `copy_script(id, <project dir>)`, then edit only what differs. Do not retype or re-read the whole script unless you need to.
- If nothing fits: write the script. Once it has run successfully, call `save_script` with a clear title, a one-line description and its usage line.
- After running a copied script, call `report(id, worked=...)`.
- Never put secrets in scripts. Read them from environment variables.
