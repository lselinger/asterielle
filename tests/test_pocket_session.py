# SPDX-FileCopyrightText: 2026 Lonny Selinger
# SPDX-License-Identifier: GPL-3.0-or-later
from unittest import TestCase

from asterielle.pocket import observe_status


class PocketSessionTest(TestCase):
    def test_saved_stack_and_final_statistics_share_the_same_session(self):
        for source, outcome in (('alpaca', 'completed'), ('simulator', 'stopped'), ('recorded', 'stopped')):
            with self.subTest(source=source, outcome=outcome):
                status = observe_status(dict(
                    phase='stopped', source=source, id='saved', independent_stack=True,
                    recorded_outcome=outcome, recorded_products=['preview'],
                    stats=dict(accepted=4, rejected=2, integration_seconds=120),
                    settings=dict(seconds=30, minutes=5)), {})

                self.assertEqual(status['stack']['accepted'], 4)
                self.assertEqual(status['stack']['rejected'], 2)
                self.assertEqual(status['stack']['integration_seconds'], 120)
                self.assertEqual(status['picture']['id'], status['session'])
                self.assertTrue(status['stop_verified'])
                self.assertFalse(status['can_stop'])
                self.assertEqual(status['outcome'], outcome)

    def test_disconnected_simulator_has_no_previous_statistics(self):
        status = observe_status(dict(phase='disconnected', source='simulator',
                                    stats=dict(accepted=2, integration_seconds=60)), {})
        self.assertNotIn('stack', status)
