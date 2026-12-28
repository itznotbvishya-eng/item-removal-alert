"""Neutral absence state machine using monotonic clock for delay calculations."""

from __future__ import annotations

from dataclasses import dataclass

from app.db.models import MonitorState


@dataclass(frozen=True)
class TransitionResult:
    """Output of a single state machine evaluation step."""

    state: MonitorState
    previous_state: MonitorState
    trigger_alert: bool = False
    item_returned: bool = False
    episode_key: str | None = None
    absence_elapsed_seconds: float = 0.0


class AbsenceStateMachine:
    """Tracks presence and continuous absence of one configured target object.

    Uses monotonic timestamps so system wall-clock jumps cannot prematurely fire
    or indefinitely stall an alert.
    """

    def __init__(
        self,
        initial_state: MonitorState = MonitorState.WAITING,
        active_episode_key: str | None = None,
    ) -> None:
        self._state = initial_state
        self._active_episode_key = active_episode_key
        self._consecutive_present = 0
        self._absence_started_mono: float | None = None
        self._episode_counter = 0

    @property
    def state(self) -> MonitorState:
        return self._state

    @property
    def active_episode_key(self) -> str | None:
        return self._active_episode_key

    def restore(self, state: MonitorState, active_episode_key: str | None) -> None:
        """Restore persisted state after an application restart."""
        self._state = state
        self._active_episode_key = active_episode_key
        self._consecutive_present = 0
        self._absence_started_mono = None

    def clear_active_alert(self) -> MonitorState:
        """Mark the current alert episode cleared after human review."""
        if self._state == MonitorState.ALERT:
            self._state = MonitorState.CLEARED
        self._active_episode_key = None
        self._absence_started_mono = None
        return self._state

    def update(
        self,
        detected_in_region: bool,
        now_monotonic: float,
        present_confirm_frames: int,
        absence_delay_seconds: float,
        frame_valid: bool = True,
    ) -> TransitionResult:
        """Advance state machine for one frame."""
        prev = self._state
        confirm_needed = max(1, int(present_confirm_frames))
        delay_needed = max(0.0, float(absence_delay_seconds))

        # Invalid/stale frames must not trigger false alerts
        if not frame_valid:
            return TransitionResult(
                state=self._state,
                previous_state=prev,
                absence_elapsed_seconds=self._elapsed_absence(now_monotonic),
            )

        if detected_in_region:
            self._consecutive_present += 1
            self._absence_started_mono = None

            if self._state in {
                MonitorState.WAITING,
                MonitorState.CLEARED,
                MonitorState.POSSIBLY_ABSENT,
                MonitorState.ALERT,
            }:
                if self._consecutive_present >= confirm_needed:
                    returned_from_alert = self._state == MonitorState.ALERT
                    self._state = MonitorState.ITEM_PRESENT
                    self._active_episode_key = None
                    return TransitionResult(
                        state=self._state,
                        previous_state=prev,
                        item_returned=returned_from_alert,
                    )
                if self._state == MonitorState.POSSIBLY_ABSENT:
                    # Brief miss recovered
                    self._state = MonitorState.ITEM_PRESENT
                    return TransitionResult(state=self._state, previous_state=prev)

            return TransitionResult(state=self._state, previous_state=prev)

        # Item not detected in this frame
        self._consecutive_present = 0

        if self._state == MonitorState.WAITING:
            # Never seen yet during startup — do not alert on unconfirmed baseline
            return TransitionResult(state=self._state, previous_state=prev)

        if self._state == MonitorState.CLEARED:
            # Already reviewed and cleared; wait for item to reappear first
            return TransitionResult(state=self._state, previous_state=prev)

        if self._state == MonitorState.ITEM_PRESENT:
            self._state = MonitorState.POSSIBLY_ABSENT
            self._absence_started_mono = now_monotonic
            return TransitionResult(
                state=self._state,
                previous_state=prev,
                absence_elapsed_seconds=0.0,
            )

        if self._state == MonitorState.POSSIBLY_ABSENT:
            if self._absence_started_mono is None or now_monotonic < self._absence_started_mono:
                self._absence_started_mono = now_monotonic
            elapsed = now_monotonic - self._absence_started_mono
            if elapsed >= delay_needed:
                self._state = MonitorState.ALERT
                self._episode_counter += 1
                if self._active_episode_key is None:
                    self._active_episode_key = (
                        f"ep-{self._episode_counter}-{int(now_monotonic * 1000)}"
                    )
                return TransitionResult(
                    state=self._state,
                    previous_state=prev,
                    trigger_alert=True,
                    episode_key=self._active_episode_key,
                    absence_elapsed_seconds=elapsed,
                )
            return TransitionResult(
                state=self._state,
                previous_state=prev,
                absence_elapsed_seconds=elapsed,
            )

        # Already in ALERT: prevent duplicate alert for the same continuous absence
        elapsed = self._elapsed_absence(now_monotonic)
        return TransitionResult(
            state=self._state,
            previous_state=prev,
            trigger_alert=False,
            absence_elapsed_seconds=elapsed,
        )

    def _elapsed_absence(self, now_monotonic: float) -> float:
        if self._absence_started_mono is None:
            return 0.0
        return max(0.0, now_monotonic - self._absence_started_mono)
