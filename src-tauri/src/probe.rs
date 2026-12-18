//! Build-only smoke test for native WebViews. Not compiled into distributable packages.
use std::{
    env, fs,
    net::{Ipv4Addr, SocketAddr, TcpListener, TcpStream},
    path::PathBuf,
    sync::mpsc,
    thread,
    time::{Duration, Instant},
};

use tauri::{AppHandle, Manager, WebviewWindow};

use crate::{environment::Result, windows, Host, PICKER};

pub fn home() -> Result<PathBuf> {
    env::var_os("ABM_QA_HOME")
        .map(PathBuf::from)
        .filter(|path| path.is_absolute() && path.is_dir())
        .ok_or("Missing test directory")
}

fn evaluate(window: &WebviewWindow, script: &str) -> String {
    let (sender, receiver) = mpsc::channel();
    let _ = window.eval_with_callback(script, move |result| {
        let _ = sender.send(result);
    });
    receiver
        .recv_timeout(Duration::from_secs(2))
        .unwrap_or_default()
}

fn wait(failure: &'static str, mut check: impl FnMut() -> bool) -> Result<()> {
    let deadline = Instant::now() + Duration::from_secs(75);
    while Instant::now() < deadline {
        if check() {
            return Ok(());
        }
        thread::sleep(Duration::from_millis(200));
    }
    Err(failure)
}

fn ready(app: &AppHandle, role: usize) -> Option<WebviewWindow> {
    let role_tag = format!("-{role}");
    let (_, win) = app
        .webview_windows()
        .into_iter()
        .find(|(name, _)| name.ends_with(&role_tag))?;
    let expected = crate::ROLES[role];
    let js = format!("document.documentElement.dataset.app === '{expected}' && document.querySelector('#root')?.innerText.length > 10");
    (evaluate(&win, &js) == "true").then_some(win)
}

fn check(app: &AppHandle) -> Result<()> {
    let picker = app
        .get_webview_window(PICKER)
        .ok_or("Missing connection picker")?;
    wait("Picker failed to call status", || {
        evaluate(
            &picker,
            "document.getElementById('version')?.textContent.startsWith('v')",
        ) == "true"
    })?;
    picker.eval("document.getElementById('remote').click(); document.getElementById('url').value='https://localhost'; document.getElementById('start').click()").map_err(|_| "Cannot select server")?;
    wait("Invalid remote origin was accepted", || {
        evaluate(
            &picker,
            "document.getElementById('error').textContent.includes('HTTPS')",
        ) == "true"
    })?;
    picker
        .eval("document.getElementById('local').click(); document.getElementById('start').click()")
        .map_err(|_| "Cannot start local test")?;
    wait("Console did not render", || ready(app, 0).is_some())?;
    let console = ready(app, 0).ok_or("Missing console")?;
    let env = {
        let host = app.state::<Host>();
        let current = host.current.lock().unwrap();
        current
            .session
            .as_ref()
            .ok_or("Missing local process")?
            .env
            .clone()
    };
    if env.remote || windows::trusted(&console).is_ok() {
        return Err("WebView privilege separation failed");
    }
    console
        .eval(
            r#"(() => {
        if (!window.__TAURI_INTERNALS__?.invoke) {window.testAccess = "missing"; return}
        window.__TAURI_INTERNALS__.invoke("status").then(
            () => {window.testAccess = "granted"}, () => {window.testAccess = "denied"})
    })()"#,
        )
        .map_err(|_| "Cannot check IPC")?;
    wait("External console reached privileged commands", || {
        evaluate(&console, "['missing','denied'].includes(window.testAccess)") == "true"
    })?;
    if evaluate(&console, "document.cookie='desktop_probe=1; Path=/; SameSite=Strict'; document.cookie.includes('desktop_probe=1')") != "true" {
        return Err("WebView cookies are unavailable");
    }
    for role in [1, 2] {
        let script = format!("(() => {{const a = document.createElement('a'); a.href='{}'; a.target='_blank'; a.rel='noreferrer'; document.body.append(a); a.click(); a.remove()}})()", env.label(role));
        console.eval(script).map_err(|_| "Cannot click site link")?;
        wait("Site link did not open a new isolated window", || {
            ready(app, role).is_some()
        })?;
    }
    let office = ready(app, 2).ok_or("Missing office")?;
    if evaluate(&office, "document.cookie.includes('desktop_probe=1')") != "false" {
        return Err("Cookies crossed local service ports");
    }
    office
        .eval(
            r#"(() => {
        const a = document.createElement('a');
        a.href=URL.createObjectURL(new Blob(['sample'], {type:'text/plain'}));
        a.download='bureau-test.txt';
        document.body.append(a);
        a.click();
        a.remove();
    })()"#,
        )
        .map_err(|_| "Cannot export demo")?;
    let folder = home()?;
    wait("Text export did not reach isolated test directory", || {
        fs::read_dir(&folder).unwrap().flatten().any(|entry| {
            entry.file_name().to_string_lossy().starts_with("bureau-")
                && fs::read(entry.path()).is_ok_and(|contents| contents == b"sample")
        })
    })?;
    if app.webview_windows().len() != 4 {
        return Err("Unexpected window count");
    }
    windows::picker(app);
    wait("Picker does not show all URLs", || {
        evaluate(
            &picker,
            "document.getElementById('office').textContent.startsWith('http://127.0.0.1:')",
        ) == "true"
    })?;
    picker.eval("document.getElementById('leave').click(); document.getElementById('disconnect').click()").map_err(|_| "Cannot disconnect")?;
    wait("Windows or child process survived disconnect", || {
        app.webview_windows().len() == 1 && env.origins.iter().all(|url| {
            let addr = SocketAddr::from((Ipv4Addr::LOCALHOST, url.port().unwrap()));
            TcpStream::connect_timeout(&addr, Duration::from_millis(150)).is_err()
        }) && evaluate(&picker, "!document.getElementById('picker').hidden && !document.getElementById('start').disabled") == "true"
    })?;
    // A second local session must have a fresh browser context, even when the
    // preferred ports are already taken. Interrupt the engine independently of the UI.
    let occupied = TcpListener::bind((Ipv4Addr::LOCALHOST, 8740)).ok();
    picker
        .eval("document.getElementById('start').click()")
        .map_err(|_| "Cannot reconnect")?;
    wait("Reconnect failed", || ready(app, 0).is_some())?;
    let next = ready(app, 0).ok_or("Missing second console")?;
    if evaluate(&next, "document.cookie.includes('desktop_probe=1')") != "false" {
        return Err("Cookies survived disconnect");
    }
    {
        let host = app.state::<Host>();
        let mut current = host.current.lock().unwrap();
        let session = current.session.as_mut().ok_or("No session after restart")?;
        if occupied.is_some() && session.env.origins[0].port() == Some(8740) {
            return Err("Occupied port was reused");
        }
        session
            .engine
            .as_mut()
            .ok_or("Automatic server switch")?
            .request_stop();
    }
    wait("Unexpected service shutdown was not reported", || {
        app.webview_windows().len() == 1
        && evaluate(&picker, "!document.getElementById('error').hidden && !document.getElementById('picker').hidden") == "true"
    })?;
    Ok(())
}

pub fn run(app: AppHandle) {
    thread::spawn(move || {
        let result = check(&app);
        if let Ok(dir) = home() {
            let _ = fs::write(dir.join("report.txt"), result.err().unwrap_or("PASS"));
        }
        app.exit(i32::from(result.is_err()));
    });
}
