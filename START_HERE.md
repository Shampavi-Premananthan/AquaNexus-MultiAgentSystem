# Start here

1. Extract the ZIP into a new folder. Open a terminal in that folder.
2. Use Python 3.11 or newer and run `python -m venv .venv`.
3. Activate it (Windows PowerShell: `.\.venv\Scripts\Activate.ps1`; macOS/Linux: `source .venv/bin/activate`).
4. Run `pip install -r requirements.txt`, then `python -m pytest -q`.
5. Run `solara run app.py`. The default dashboard closes a boundary link at tick 240 and reopens it at 288. Reset after changing parameters.
6. Read `report/resilience.md` for the viva and new experiment. Original recordings and results are historical, not validation of the revision.

## Dashboard navigation

- **Network overview:** live map and zone service levels. Agent message overlay is off initially; enable it to inspect communication.
- **Performance:** water loss, fairness, pressure and message charts.
- **Incidents:** boundary-link outage/recovery events and leak timeline.
- Use the existing sidebar for model parameters, reset, play and step. Collapse it using the top-left menu to give the map more space.
