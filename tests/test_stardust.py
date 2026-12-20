# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
"""Guard the WISH form's navigation and progressive-disclosure contract."""
from html.parser import HTMLParser
from pathlib import Path
from unittest import TestCase


class Controls(HTMLParser):
    def __init__(self):
        super().__init__()
        self.entries = {}
        self.stack = []

    def handle_starttag(self, tag, attrs):
        data = dict(attrs)
        if data.get('id'):
            self.entries[data['id']] = (tag, data, tuple(self.stack))
        if tag not in ('input', 'meta', 'link', 'img', 'br', 'hr', 'source', 'area', 'wbr'):
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag in self.stack:
            while self.stack.pop() != tag:
                pass


class WishJourneyContract(TestCase):
    def setUp(self):
        self.controls = Controls()
        self.controls.feed((Path(__file__).resolve().parents[1]/'web/planner.html').read_text())

    def test_recommendation_preserves_explicit_assessment_and_execution_review(self):
        controls = self.controls.entries
        self.assertEqual(controls['wish-programme'][1]['type'], 'button')
        self.assertEqual(controls['wish-run'][1]['type'], 'submit')
        for field in ('wish-date', 'wish-start', 'wish-end', 'wish-nights', 'wish-next-day',
                      'choreo-date', 'choreo-start', 'choreo-end', 'choreo-late',
                      'choreo-wishes', 'choreo-assess'):
            self.assertIn(field, controls)

    def test_programme_preferences_remain_open_and_editable_before_proposal(self):
        controls = self.controls.entries
        tag, attrs, _ = controls['choreo-options']
        self.assertEqual(tag, 'details')
        self.assertIn('open', attrs)
        self.assertIn('details', controls['choreo-date'][2])
        self.assertIn('details', controls['choreo-assess'][2])

    def test_capture_and_weather_options_remain_available_in_disclosure(self):
        controls = self.controls.entries
        for field in ('wish-priority', 'wish-filter', 'wish-seconds', 'wish-strict', 'wish-moon'):
            self.assertIn('details', controls[field][2])
        self.assertNotIn('details', controls['wish-minutes'][2])
