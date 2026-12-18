//! Closing stdin asks run.py to drain its services, including when the window process dies.
use std::{
    env,
    fs::{self, File},
    net::{Ipv4Addr, TcpListener},
    path::Path,
    process::{Child, Command, Stdio},
    thread,
    time::{Duration, Instant},
};

use serde::Deserialize;
use uuid::Uuid;

use crate::environment::{client, fetch, Environment, Result, ROLES};

const START_FAILED: &str =
    "Не удалось запустить три службы. Проверьте место на диске и доступ к локальным портам.";
const DISK_ERROR: &str = "Нет доступа к папке данных приложения.";
pub const ENGINE_LOST: &str = "Одна из локальных служб остановилась. Запустите стенд заново. Данные сохранены в папке приложения.";

pub struct Engine {
    child: Child,
    _lock: File,
}

#[derive(Deserialize)]
struct Health {
    ok: bool,
    service: String,
    run: String,
}

fn available(base: u16) -> bool {
    (base..base + 3)
        .map(|port| TcpListener::bind((Ipv4Addr::LOCALHOST, port)))
        .collect::<std::io::Result<Vec<_>>>()
        .is_ok()
}

fn choose_port() -> Result<u16> {
    std::iter::once(8740)
        .chain((0..32).map(|_| 20_000 + (Uuid::new_v4().as_u128() % 28_000) as u16))
        .find(|port| available(*port))
        .ok_or(START_FAILED)
}

fn ready(agent: &ureq::Agent, env: &Environment, marker: &str) -> bool {
    env.origins.iter().zip(ROLES).all(|(origin, role)| {
        fetch::<Health>(agent, origin, "/health")
            .is_some_and(|h| h.ok && h.service == role && h.run == marker)
    })
}

impl Engine {
    pub fn start(home: &Path) -> Result<(Self, Environment)> {
        fs::create_dir_all(home).map_err(|_| DISK_ERROR)?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            fs::set_permissions(home, fs::Permissions::from_mode(0o700)).map_err(|_| DISK_ERROR)?;
        }
        let lock = File::options()
            .create(true)
            .read(true)
            .write(true)
            .truncate(false)
            .open(home.join("desktop.lock"))
            .map_err(|_| DISK_ERROR)?;
        lock.try_lock()
            .map_err(|_| "Стенд уже работает в другом окне приложения.")?;
        let port = choose_port()?;
        let marker = Uuid::new_v4().to_string();
        let executable = env::current_exe()
            .map_err(|_| START_FAILED)?
            .with_file_name(format!("abm-engine{}", env::consts::EXE_SUFFIX));
        let mut command = Command::new(executable);
        for (key, _) in env::vars_os() {
            if key
                .to_string_lossy()
                .to_ascii_uppercase()
                .starts_with("ABM_")
            {
                command.env_remove(key);
            }
        }
        command
            .current_dir(home)
            .env("ABM_INSTANCE", &marker)
            .args([
                "--role",
                "all",
                "--stdio",
                "--port",
                &port.to_string(),
                "--home",
            ])
            .arg(home)
            .stdin(Stdio::piped())
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
        }
        let child = command.spawn().map_err(|_| "Локальный модуль отсутствует или заблокирован системой. Проверьте установку приложения.")?;
        let mut engine = Self { child, _lock: lock };
        let environment = Environment::local(port);
        let agent = client(1);
        let deadline = Instant::now() + Duration::from_secs(60);
        while Instant::now() < deadline && engine.running() {
            if ready(&agent, &environment, &marker) {
                return Ok((engine, environment));
            }
            thread::sleep(Duration::from_millis(180));
        }
        Err(START_FAILED)
    }

    pub fn request_stop(&mut self) {
        drop(self.child.stdin.take());
    }

    pub fn running(&mut self) -> bool {
        matches!(self.child.try_wait(), Ok(None))
    }
}

impl Drop for Engine {
    fn drop(&mut self) {
        self.request_stop();
        let deadline = Instant::now() + Duration::from_secs(12);
        while self.running() && Instant::now() < deadline {
            thread::sleep(Duration::from_millis(100));
        }
        if self.running() {
            let _ = self.child.kill();
        }
        let _ = self.child.wait();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};

    #[test]
    fn occupied_ports_are_skipped() {
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
        let port = listener.local_addr().unwrap().port();
        if port < 65_533 {
            assert!(!available(port));
        }
        assert!((8740..48_000).contains(&choose_port().unwrap()));
    }

    #[test]
    fn another_process_cannot_pass_by_returning_only_ok() {
        let fake = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
        let port = fake.local_addr().unwrap().port();
        let env = Environment::local(port.min(65_533));
        if port > 65_533 {
            return;
        }
        let server = thread::spawn(move || {
            let (mut socket, _) = fake.accept().unwrap();
            let mut request = [0u8; 2048];
            let _ = socket.read(&mut request).unwrap();
            let body = r#"{"ok":true,"service":"console","run":"somebody-else"}"#;
            write!(
                socket,
                "HTTP/1.1 200 OK\r\nContent-Length: {}\r\n\r\n{}",
                body.len(),
                body
            )
            .unwrap();
        });
        assert!(!ready(&client(2), &env, "our-process"));
        server.join().unwrap();
    }
}
