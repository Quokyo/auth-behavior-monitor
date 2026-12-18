#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

mod engine;
mod environment;
#[cfg(feature = "desktop-check")]
mod probe;
mod windows;

use std::{sync::Mutex, thread, time::Duration};

use serde::Serialize;
use tauri::{AppHandle, Manager, RunEvent, WebviewWindow, WindowEvent};
use uuid::Uuid;

use engine::{Engine, ENGINE_LOST};
use environment::{Environment, Result, ROLES};

const PICKER: &str = "launcher";
const INACTIVE: &str = "Выберите локальный стенд или сервер.";
const FAILED: &str = "Не удалось выполнить действие. Повторите попытку.";

struct Session {
    id: Uuid,
    env: Environment,
    engine: Option<Engine>,
}

#[derive(Default)]
struct Current {
    session: Option<Session>,
    error: Option<&'static str>,
}

#[derive(Default)]
struct Host {
    current: Mutex<Current>,
    // Native window creation waits for the UI thread on Windows. Only worker threads take
    // this lock. The short-lived current lock is always released before any UI calls.
    transition: Mutex<()>,
}

#[derive(Serialize)]
struct Status {
    version: &'static str,
    mode: Option<&'static str>,
    origins: Vec<String>,
    error: Option<&'static str>,
}

#[tauri::command]
async fn status(window: WebviewWindow, state: tauri::State<'_, Host>) -> Result<Status> {
    windows::trusted(&window)?;
    let mut current = state.current.lock().map_err(|_| FAILED)?;
    let mut status = Status {
        version: env!("CARGO_PKG_VERSION"),
        mode: None,
        origins: vec![],
        error: current.error.take(),
    };
    if let Some(session) = &current.session {
        status.mode = Some(if session.env.remote {
            "remote"
        } else {
            "local"
        });
        status.origins = (0..ROLES.len()).map(|i| session.env.label(i)).collect();
    }
    Ok(status)
}

fn begin(app: &AppHandle, origin: Option<String>) -> Result<()> {
    let host = app.state::<Host>();
    if host.current.lock().map_err(|_| FAILED)?.session.is_some() {
        return Err("Сначала отключитесь от текущей среды.");
    }
    let id = Uuid::new_v4();
    let (env, engine) = match origin {
        Some(value) => (Environment::remote(&value)?, None),
        None => {
            #[cfg(feature = "desktop-check")]
            let home = probe::home()?.join("test");
            #[cfg(not(feature = "desktop-check"))]
            let home = app
                .path()
                .app_local_data_dir()
                .map_err(|_| FAILED)?
                .join("local");
            let (engine, env) = Engine::start(&home)?;
            (env, Some(engine))
        }
    };
    let local = engine.is_some();
    host.current.lock().map_err(|_| FAILED)?.session = Some(Session { id, env, engine });
    if let Err(message) = open(app, Some(id), 0, false) {
        end(app, None)?;
        return Err(message);
    }
    if local {
        watch(app.clone(), id);
    }
    Ok(())
}

fn open(app: &AppHandle, source: Option<Uuid>, role: usize, reload: bool) -> Result<()> {
    let (id, env) = {
        let host = app.state::<Host>();
        let current = host.current.lock().map_err(|_| FAILED)?;
        let session = current.session.as_ref().ok_or(INACTIVE)?;
        if role >= ROLES.len() || source.is_some_and(|id| id != session.id) {
            return Err(INACTIVE);
        }
        (session.id, session.env.clone())
    };
    windows::workspace(app, id, env, role, reload)?;
    if let Some(picker) = app.get_webview_window(PICKER) {
        let _ = picker.hide();
    }
    Ok(())
}

fn end(app: &AppHandle, error: Option<&'static str>) -> Result<()> {
    for (name, window) in app.webview_windows() {
        if name != PICKER {
            window
                .destroy()
                .map_err(|_| "Закройте рабочие окна и повторите отключение.")?;
        }
    }
    let old = {
        let host = app.state::<Host>();
        let mut current = host.current.lock().map_err(|_| FAILED)?;
        current.error = error;
        current.session.take()
    };
    drop(old);
    windows::picker(app);
    Ok(())
}

fn watch(app: AppHandle, id: Uuid) {
    thread::spawn(move || loop {
        thread::sleep(Duration::from_millis(650));
        let host = app.state::<Host>();
        {
            let Ok(mut current) = host.current.lock() else {
                return;
            };
            let Some(active) = &mut current.session else {
                return;
            };
            if active.id != id {
                return;
            }
            if active.engine.as_mut().is_some_and(Engine::running) {
                continue;
            }
        }
        let Ok(_lock) = host.transition.lock() else {
            return;
        };
        let still_active = host
            .current
            .lock()
            .is_ok_and(|s| s.session.as_ref().is_some_and(|s| s.id == id));
        if still_active {
            let _ = end(&app, Some(ENGINE_LOST));
        }
        return;
    });
}

async fn action(
    window: WebviewWindow,
    operation: impl FnOnce(&AppHandle) -> Result<()> + Send + 'static,
) -> Result<()> {
    windows::trusted(&window)?;
    let app = window.app_handle().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let host = app.state::<Host>();
        let _lock = host.transition.lock().map_err(|_| FAILED)?;
        operation(&app)
    })
    .await
    .map_err(|_| FAILED)?
}

#[tauri::command]
async fn connect(window: WebviewWindow, origin: Option<String>) -> Result<()> {
    action(window, move |app| begin(app, origin)).await
}

#[tauri::command]
async fn disconnect(window: WebviewWindow) -> Result<()> {
    action(window, |app| end(app, None)).await
}

#[tauri::command]
async fn show_workspace(window: WebviewWindow, role: usize) -> Result<()> {
    action(window, move |app| open(app, None, role, false)).await
}

fn native_open(app: &AppHandle, source: Option<Uuid>, role: usize, reload: bool) {
    let app = app.clone();
    tauri::async_runtime::spawn_blocking(move || {
        let host = app.state::<Host>();
        let Ok(_lock) = host.transition.lock() else {
            return;
        };
        if let Err(message) = open(&app, source, role, reload) {
            if source.is_some() && message == INACTIVE {
                return;
            }
            if let Ok(mut current) = host.current.lock() {
                current.error = Some(message);
            }
            windows::picker(&app);
        }
    });
}

fn main() {
    let app = tauri::Builder::default()
        .manage(Host::default())
        .menu(windows::menu)
        .on_menu_event(windows::menu_event)
        .invoke_handler(tauri::generate_handler![
            status,
            connect,
            disconnect,
            show_workspace
        ])
        .setup(|app| {
            windows::create_picker(app.handle())?;
            #[cfg(feature = "desktop-check")]
            probe::run(app.handle().clone());
            Ok(())
        })
        .on_window_event(|window, event| {
            let app = window.app_handle();
            match event {
                WindowEvent::CloseRequested { api, .. } if window.label() == PICKER => {
                    if app.webview_windows().len() > 1 {
                        api.prevent_close();
                        let _ = window.hide();
                    }
                }
                WindowEvent::Destroyed
                    if window.label() != PICKER
                        && (window.label().ends_with("-0")
                            || app
                                .webview_windows()
                                .keys()
                                .all(|label| label == PICKER || label == window.label())) =>
                {
                    windows::picker(app);
                }
                _ => {}
            }
        })
        .build(tauri::generate_context!())
        .expect("Не удалось запустить приложение");
    app.run(|app, event| match event {
        RunEvent::Exit => {
            let host = app.state::<Host>();
            let old = host.current.lock().ok().and_then(|mut s| s.session.take());
            drop(old);
        }
        #[cfg(target_os = "macos")]
        RunEvent::Reopen {
            has_visible_windows: false,
            ..
        } => windows::picker(app),
        _ => {}
    });
}
