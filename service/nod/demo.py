"""A small, editable sample project with no live agent or external assets."""
import base64
from html import escape


def slots(labels, warm=False):
    bg, color = ("#fff1dd", "#964616") if warm else ("#eeebff", "#5040c8")
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="360" height="106"><rect width="360" height="106" fill="{bg}"/>'
    for i, label in enumerate(labels):
        x = 20 + i * 110
        svg += f'<rect x="{x}" y="29" width="100" height="48" rx="12" fill="{color if i == 2 else "white"}"/>'
        svg += f'<text x="{x + 50}" y="59" font-family="sans-serif" font-weight="600" font-size="16" text-anchor="middle" fill="{"white" if i == 2 else "#24233e"}">{escape(label)}</text>'
    return base64.b64encode((svg + "</svg>").encode()).decode()


def example():
    grouped = [
        {"title":"Part of day", "actions":[
            {"label":"Morning","to":1}, {"label":"Evening","to":2}]},
        {"title":"Morning", "actions":[{"label":"09:00","to":3}]},
        {"title":"Evening", "actions":[{"label":"18:00","to":4}]},
        {"title":"Selected · 09:00"},
        {"title":"Selected · 18:00"}]
    flat = [{"title":"Choose a time","actions":[
        {"label":"09:00","to":1},{"label":"18:00","to":2}]},*grouped[3:]]
    return {"data": {"title": "Book a class", "project": "Iris Studio",
        "questions": [
            {"id": "time", "title": "How should we show open times?",
             "context": "The studio offers up to 20 time slots a day.",
             "explanations": {
                 "beginner": "Would you rather pick evening first or see every time at once?",
                 "builder": "Grouping adds a tap but reduces scrolling on busy days.",
                 "expert": "Compare a two-step slot filter with a flat list sorted by local time."},
             "risk": "routine", "options": [
                {"label": "Group by time of day", "recommended": True, "image": "parts.svg",
                 "prototype": grouped,
                 "why": "Evening classes are easier to find on a phone.",
                 "tradeoff": "One more tap to choose a time.", "reversible": True},
                {"label": "Show every time", "image": "all.svg", "reversible": True,
                 "prototype": flat,
                 "why": "See exact times at a glance.",
                 "tradeoff": "On a busy screen you may need to scroll."}]},
            {"id": "hold", "type": "number", "title": "How long should we hold a spot?",
             "context": "Ten minutes is enough for a short form. A longer hold keeps others waiting.",
             "number": {"min": 5, "max": 30, "step": 5, "unit": "min",
                        "presets": [{"value": 5}, {"value": 10, "recommended": True}, {"value": 20}]}},
            {"id": "reminder", "risk": "cost", "title": "Send a paid text reminder?",
             "context": "The studio already sends a confirmation email. This sample never incurs a charge.",
             "options": [{"label": "Email only", "recommended": True,
                          "why": "No additional cost. You can add texts later."},
                         {"label": "Add a text",
                          "impact": {
                              "cost":"At €0.05 per text, 200 reminders a month cost €10.",
                              "privacy":"The SMS provider receives clients’ phone numbers."}}]}]},
        "images": {"parts.svg": slots(["Morning", "Afternoon", "Evening"]),
                   "all.svg": slots(["16:00", "17:00", "18:00"], True)}}
