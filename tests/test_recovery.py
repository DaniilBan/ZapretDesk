import unittest
from zapretdesk.recovery import RecoveryState


class RecoveryPolicyTests(unittest.TestCase):
    def test_two_failures_required_and_one_attempt_per_episode(self):
        s=RecoveryState();s.manual(True)
        s.observe(False,100,True);self.assertFalse(s.ready(100))
        s.observe(False,190,True);self.assertTrue(s.ready(190))
        s.reason='';s.spent=True;s.last_attempt=190
        for now in (280,1000,2000):s.observe(False,now,True)
        self.assertFalse(s.ready(2000))

    def test_success_resets_episode_but_preserves_cooldown(self):
        s=RecoveryState(wanted=True,spent=True,last_attempt=100)
        s.observe(True,110,True)
        s.observe(False,200,True);s.observe(False,300,True)
        self.assertFalse(s.ready(699));self.assertTrue(s.ready(700))

    def test_manual_off_cancels_all_pending_actions(self):
        for reason in ('repair','pause','wake'):
            s=RecoveryState(wanted=True,reason=reason,due=100,pause_until=100 if reason=='pause' else 0)
            old=s.generation;s.manual(False);s.wake(200,True);s.observe(False,300,True)
            self.assertFalse(s.ready(9999));self.assertGreater(s.generation,old)

    def test_pause_deadline_and_wake_do_not_extend_pause(self):
        s=RecoveryState();s.pause(100,5);s.wake(350,True)
        self.assertEqual(s.reason,'pause');self.assertFalse(s.ready(399));self.assertTrue(s.ready(400))

    def test_pause_blocks_monitor_and_manual_on_resumes_early(self):
        s=RecoveryState();s.pause(100,15)
        s.observe(False,200,True);s.observe(False,300,True)
        self.assertEqual(s.failures,0)
        s.manual(True);self.assertEqual(s.pause_until,0);self.assertFalse(s.ready(9999))

    def test_wake_respects_intent_and_setting(self):
        s=RecoveryState();s.wake(100,True);self.assertFalse(s.ready(200))
        s.manual(True);s.wake(100,False);self.assertFalse(s.ready(200))
        s.wake(100,True);self.assertFalse(s.ready(114));self.assertTrue(s.ready(115))

    def test_disabled_recovery_never_queues_restart(self):
        s=RecoveryState(wanted=True)
        for _ in range(5):s.observe(False,100,False)
        self.assertFalse(s.ready(10000))

    def test_pause_does_not_survive_new_session(self):
        s=RecoveryState();s.pause(100,30)
        self.assertFalse(RecoveryState().ready(99999))

    def test_modules_independent(self):
        a,b=RecoveryState(),RecoveryState();a.pause(100,5);b.manual(True)
        a.manual(False);self.assertTrue(b.wanted)

    def test_invalid_duration_rejected(self):
        with self.assertRaises(ValueError):RecoveryState().pause(100,0)
