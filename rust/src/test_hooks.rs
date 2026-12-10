//! Lets tests see retry waits instead of sleeping through them, and the
//! debug records the `log` facade receives.

use std::cell::RefCell;
use std::sync::Once;
use std::time::Duration;

/// A record: its target, level and message.
type Record = (String, log::Level, String);

thread_local! {
    static WAITS: RefCell<Option<Vec<Duration>>> = const { RefCell::new(None) };
    static LOGS: RefCell<Option<Vec<Record>>> = const { RefCell::new(None) };
}

/// Records a wait when this thread records them. Returns whether it did, in
/// which case the caller does not sleep.
pub(crate) fn record_wait(wait: Duration) -> bool {
    WAITS.with(|w| match w.borrow_mut().as_mut() {
        Some(list) => {
            list.push(wait);
            true
        }
        None => false,
    })
}

/// Starts recording waits on this thread, dropping any recorded before.
pub(crate) fn start_recording() {
    WAITS.with(|w| *w.borrow_mut() = Some(Vec::new()));
}

/// The waits recorded since `start_recording`, clearing them.
pub(crate) fn take_waits() -> Vec<Duration> {
    WAITS.with(|w| {
        w.borrow_mut()
            .as_mut()
            .map(std::mem::take)
            .unwrap_or_default()
    })
}

/// A real `log::Log` for the whole test binary. It keeps the records of the
/// threads that record them, so tests running in parallel do not mix.
struct Recorder;

impl log::Log for Recorder {
    fn enabled(&self, metadata: &log::Metadata<'_>) -> bool {
        metadata.target().starts_with("keenable")
    }

    fn log(&self, record: &log::Record<'_>) {
        if !self.enabled(record.metadata()) {
            return;
        }
        let _ = LOGS.try_with(|l| {
            if let Some(list) = l.borrow_mut().as_mut() {
                list.push((
                    record.target().to_string(),
                    record.level(),
                    record.args().to_string(),
                ));
            }
        });
    }

    fn flush(&self) {}
}

static RECORDER: Recorder = Recorder;

/// Installs the recorder as the `log` logger, once, and starts recording this
/// thread's records, dropping any recorded before.
pub(crate) fn start_recording_logs() {
    static INSTALL: Once = Once::new();
    INSTALL.call_once(|| {
        log::set_logger(&RECORDER).expect("no other logger is installed in tests");
        log::set_max_level(log::LevelFilter::Debug);
    });
    LOGS.with(|l| *l.borrow_mut() = Some(Vec::new()));
}

/// The messages recorded since `start_recording_logs`, clearing them. Fails
/// unless every record has the `keenable` target and the debug level.
pub(crate) fn take_logs() -> Vec<String> {
    let records = LOGS.with(|l| {
        l.borrow_mut()
            .as_mut()
            .map(std::mem::take)
            .unwrap_or_default()
    });
    records
        .into_iter()
        .map(|(target, level, message)| {
            assert_eq!(target, "keenable", "{message}");
            assert_eq!(level, log::Level::Debug, "{message}");
            message
        })
        .collect()
}
