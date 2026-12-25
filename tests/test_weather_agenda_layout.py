"""Browser regressions for agenda card fitting (requires Chromium)."""
import json
import os
import re
import subprocess
from html import unescape
from pathlib import Path

import pytest

from plugins.weather.weather import Weather
from utils.app_utils import get_fonts
from utils.image_utils import _find_chromium_binary


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
ICONS = SRC / "plugins" / "weather" / "icons"
CHROMIUM = os.environ.get("INKYPI_TEST_CHROMIUM") or _find_chromium_binary()


def _render_agenda(margin, event_counts, forecast_style):
    """A real agenda template with four days, without network calls.

    Leave the hourly chart empty: its container still reserves the same space,
    and the layout test can run even without the downloaded Chart.js vendor.
    """
    forecast = {
        "icon": str(ICONS / "10d.png"), "low": 12, "high": 21,
        "low_alt": 54, "high_alt": 70, "alt_unit": "°F", "uvi": 8,
        "rain_pct": 29, "rain_amount": 0, "wind_speed": 15, "wind_unit": "km/h",
    }
    outlooks = ["Drizzle 9 AM–10 AM", "Sunny all day", "Drizzle 7 PM–midnight",
                "Heavy rain, 12 PM–midnight"]
    cards = [
        {
            "label": label,
            "events": [{"time": "All Day", "title": f"Event {i + 1}", "color": "#007BFF"}
                       for i in range(count)],
            "forecast": forecast,
            "details": {"outlook": outlook, "rain": "12a-10a", "wind": "SE · gusts 32"}
            if forecast_style == "timed" else None,
            "chart": {"temperature": [12, 21], "rain": [0, 0], "uv": [0, 8]}
            if forecast_style == "chart" else None,
        }
        for label, count, outlook in zip(
            ["Sat 12/26", "Sun 12/27", "Mon 12/28", "Tue 12/29"], event_counts, outlooks
        )
    ]
    return Weather({"id": "weather"}).env.get_template("agenda.html").render(
        plugin_settings={
            "displayGraph": "true", "displayGraphUV": "false", "showSecondaryTemp": "true",
            "backgroundOption": "color", "backgroundColor": "#ffffff", "textColor": "#000000",
            "margin": margin,
        },
        units="metric", current_temperature="14", current_temperature_alt="57",
        temperature_unit="°C", temperature_unit_alt="°F", current_date="Saturday, December 26",
        current_day_icon=str(ICONS / "03d.png"), agenda_events=cards,
        agenda_wx_icons={name: str(ICONS / filename) for name, filename in
                         [("uvi", "uvi.png"), ("precip", "09d.png"), ("wind", "wind.png")]},
        hourly_chart=[], wind_unit="km/h",
        style_sheets=[str(SRC / "plugins/base_plugin/render/plugin.css"),
                      str(SRC / "plugins/weather/render/agenda.css")],
        font_faces=get_fonts(), static_dir=str(SRC / "static"),
    )


@pytest.mark.skipif(not CHROMIUM, reason="Chromium is needed to measure rendered card heights")
@pytest.mark.parametrize(
    "margin,counts,style,expected",
    [
        (10, [1, 1, 3, 3], "timed", 4),  # previously dropped the fourth by 4px
        (20, [3, 3, 3, 3], "timed", 4),  # all days need their three event rows
        (20, [1, 6, 3, 3], "timed", 3),  # a busy day really needs more room
        (20, [1, 1, 3, 6], "timed", 3),  # a busy fourth day is omitted, not today
        (20, [1, 1, 3, 3], "summary", 4),
        (20, [1, 1, 3, 3], "chart", 4),
    ],
)
def test_agenda_retains_four_days_when_contents_fit(tmp_path, margin, counts, style, expected):
    html = _render_agenda(margin, counts, style)
    # Collect measurements after the template's font-dependent layout has run.
    probe = """
    <script>
      window.addEventListener('load', () => {
        document.fonts.ready.then(() => setTimeout(() => {
          const col = document.querySelector('.wa-agenda-col');
          const cards = [...col.querySelectorAll('.wa-agenda-day')];
          const visible = cards.filter(c => getComputedStyle(c).display !== 'none');
          const colBottom = col.getBoundingClientRect().bottom;
          document.body.dataset.agendaFit = JSON.stringify({
            labels: visible.map(c => c.querySelector('.wa-agenda-day-label').textContent),
            expanded: visible.map(c => c.classList.contains('wa-agenda-day--expanded')),
            fits: visible.every(c => c.getBoundingClientRect().bottom <= colBottom + 1),
            noEventOverflow: visible.every(c => {
              const events = c.querySelector('.wa-agenda-day-events');
              return events.scrollHeight <= events.clientHeight + 1;
            }),
            noWeatherOverflow: visible.every(c => {
              const weather = c.querySelector('.wa-agenda-day-wx');
              // The summary icon intentionally extends a little into the card's padding.
              if (weather.querySelector('.wa-wx-icon')) {
                return [...weather.children].every(child =>
                  child.getBoundingClientRect().bottom <= c.getBoundingClientRect().bottom + 1);
              }
              return weather.scrollHeight <= weather.clientHeight + 1;
            }),
          });
        }, 200));
      });
    </script>
    """
    page = tmp_path / "agenda.html"
    page.write_text(html.replace("</body>", probe + "</body>"), encoding="utf-8")
    result = subprocess.run(
        [CHROMIUM, "--headless", "--no-sandbox", "--single-process", "--no-zygote",
         "--in-process-gpu", "--disable-gpu", "--disable-background-networking",
         f"--user-data-dir={tmp_path / 'chrome'}", "--window-size=1600,1200",
         "--dump-dom", "--virtual-time-budget=2000", page.as_uri()],
        capture_output=True, text=True, timeout=30, check=True,
    )
    match = re.search(r'data-agenda-fit="([^"]*)"', result.stdout)
    assert match, "Chromium did not report the agenda layout"
    fit = json.loads(unescape(match.group(1)))
    assert fit["labels"] == ["Sat 12/26", "Sun 12/27", "Mon 12/28", "Tue 12/29"][:expected]
    assert fit["expanded"] == [expected < 4] * expected
    assert fit["fits"]
    assert fit["noEventOverflow"]
    assert fit["noWeatherOverflow"]
