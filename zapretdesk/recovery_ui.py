"""UI-thread coordinator; network and process operations use existing workers."""
import time
from PySide6.QtCore import QObject, QTimer
from .recovery import RecoveryState
from .core import checkpoint, internet_available, discord_probe
from .telegram import tg_probe


class RecoveryManager(QObject):
    def __init__(self, host):
        super().__init__(host)
        self.host = host
        self.states = {name: RecoveryState() for name in ('zapret', 'telegram')}
        self.last_tick = time.time()
        self.last_wake = -1e20
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        if not host.preview:
            self.timer.start(2000)

    def panel(self, name):
        return self.host if name == 'zapret' else self.host.tg

    def option(self, name, key):
        return getattr(self.host.settings, key) if name == 'zapret' else self.host.tg.opts[key]

    def busy(self):
        return bool(self.host.worker or self.host.tg.worker or self.host.help.worker or self.host.engine.service_open())

    def intent(self, name, enabled):
        self.states[name].manual(enabled)

    def stop(self):
        self.timer.stop()
        for state in self.states.values():
            state.manual(False)

    def changed(self, name):
        state = self.states[name]
        if state.reason == 'repair' and not self.option(name, 'auto_repair'):
            state.reason = ''; state.due = 0
        if state.reason == 'wake' and not self.option(name, 'resume_after_sleep'):
            state.reason = ''; state.due = 0

    def observe(self, name, ok):
        self.states[name].observe(ok, time.time(), self.option(name, 'auto_repair'))

    def wake(self):
        now = time.time()
        if now - self.last_wake < 30:
            return
        self.last_wake = now
        for name, state in self.states.items():
            state.wake(now, self.option(name, 'resume_after_sleep'))
            if state.reason == 'wake':
                self.panel(name).log('После сна проверим соединение через 15 секунд.')

    def background(self, name):
        p = self.panel(name)
        state = self.states[name]
        if self.busy() or state.pause_until or state.reason:
            return
        if p.engine.running() or state.wanted:
            p.check(True)

    def run(self, name, title, work, done=None, cancellable=True):
        p = self.panel(name)
        if name == 'zapret':
            p.run_work(title, work, done, quiet=True, cancellable=cancellable)
        else:
            p.run(title, work, done, quiet=True, cancellable=cancellable)

    def pause(self, name, minutes):
        p = self.panel(name)
        if self.host.preview or self.busy() or not p.engine.running():
            return
        state = self.states[name]
        state.pause(time.time(), minutes)
        title = 'Остановка обхода: пауза…' if name == 'zapret' else 'Останавливаем TgWsProxy: пауза…'
        self.run(name, title, lambda c,l: p.engine.stop(), cancellable=False)
        if p.worker:
            p.worker.error.connect(lambda _: state.manual(False))
        else:
            state.manual(False)
        p.log(f'Пауза {minutes} мин. Возврат можно отменить в меню трея.')

    def cancel_pause(self, name):
        if self.states[name].pause_until:
            self.states[name].manual(False)
            self.panel(name).log('Автоматический возврат после паузы отменён.')

    def tick(self):
        now = time.time()
        if now - self.last_tick > 60:
            self.wake()  # Fallback for missed power notifications / event-loop suspension.
        self.last_tick = now
        if self.host.quitting or self.host.preview or self.busy():
            return
        for name, state in self.states.items():
            self.changed(name)
            if state.ready(now):
                self.execute(name)
                break

    def execute(self, name):
        state = self.states[name]
        p = self.panel(name)
        reason = state.reason
        generation = state.generation
        now = time.time()
        allowed_restart = not state.spent and now - state.last_attempt >= 600
        state.reason = ''; state.due = 0; state.pause_until = 0
        # Reserve the attempt even if a worker raises. Offline checks refund it.
        old_spent, old_attempt = state.spent, state.last_attempt
        if reason != 'pause' and allowed_restart:
            state.spent = True; state.last_attempt = now
        strategy = self.host.settings.strategy
        dc = self.host.tg.opts['dc']

        def probe(cancel):
            return discord_probe(cancel) if name == 'zapret' else tg_probe(p.store.config(), cancel, dc)

        def work(cancel, log):
            checkpoint(cancel)
            if reason == 'wake' and p.engine.running():
                result = probe(cancel)
                if result.ok:
                    return {'probe': result, 'healthy': True}
            if reason != 'pause':
                if not internet_available(cancel):
                    return {'offline': True}
                if not allowed_restart:
                    return {'blocked': True}
            checkpoint(cancel)
            if not state.wanted or state.generation != generation:
                return {'stale': True}
            log('Возвращаем подключение после паузы…' if reason == 'pause' else
                'Восстанавливаем соединение: один перезапуск текущего варианта…')
            p.engine.stop()
            checkpoint(cancel)
            if name == 'zapret':
                p.controller(log).start(strategy, cancel)
            else:
                p.engine.start(p.store.current, cancel)
            return {'probe': probe(cancel)}

        def done(result):
            if state.generation != generation or not state.wanted:
                return
            if result.get('offline'):
                state.spent, state.last_attempt = old_spent, old_attempt
                state.reason = reason; state.due = time.time() + 90
                p.log('Контрольные сайты не ответили. Перезапуск отложен; повторная проверка через 90 секунд.')
                return
            if result.get('blocked'):
                p.notice.setText('Автовосстановление ограничено. Проверьте сеть и запустите ручной подбор при необходимости.')
                p.notice.show()
                return
            response = result.get('probe')
            if response:
                (p.display_probe if name == 'zapret' else p.show_probe)(response)
                if result.get('healthy'):
                    state.last_attempt = old_attempt
                state.observe(response.ok, time.time(), False)
                if not response.ok:
                    state.spent = True
                    p.log('Соединение не восстановлено. Автоповторы остановлены; доступен ручной подбор.')

        title = ('Проверка Discord: ' if name == 'zapret' else 'Проверяем MTProto: ') + {
            'wake': 'после сна…', 'repair': 'автовосстановление…', 'pause': 'возврат после паузы…'}[reason]
        self.run(name, title, work, done)
        if p.worker:
            p.worker.error.connect(lambda _: self.failed(name, generation))

    def failed(self, name, generation):
        state = self.states[name]
        if state.generation == generation:
            state.spent = True
            self.panel(name).log('Автоматическая операция не завершена. Повторите подключение вручную.')

    def caption(self, name):
        state = self.states[name]
        if not state.pause_until:
            return ''
        seconds = max(0, int(state.pause_until - time.time()))
        return f'Пауза · возврат через {seconds//60:02d}:{seconds%60:02d}'
