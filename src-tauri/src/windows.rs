use std::path::Path;

use tauri::{
    menu::{Menu, MenuBuilder, MenuEvent, MenuItemBuilder, SubmenuBuilder},
    webview::{DownloadEvent, NewWindowResponse, PermissionResponse},
    window::Color,
    AppHandle, Manager, Theme, WebviewUrl, WebviewWindow, WebviewWindowBuilder, Wry,
};
use url::Url;
use uuid::Uuid;

use crate::{
    environment::{Environment, Result, ROLES},
    native_open, PICKER,
};

const TITLES: [&str; 3] = ["Контур входа", "Модуль", "Бюро"];
const WINDOW_ERROR: &str =
    "Не удалось открыть окно. Проверьте системный компонент просмотра веб-страниц.";

fn is_packaged(url: &Url) -> bool {
    let host = if cfg!(windows) {
        ("http", "tauri.localhost")
    } else {
        ("tauri", "localhost")
    };
    url.scheme() == host.0
        && url.host_str() == Some(host.1)
        && url.port().is_none()
        && url.username().is_empty()
        && url.password().is_none()
        && url.query().is_none()
        && url.fragment().is_none()
        && matches!(url.path(), "" | "/" | "/index.html")
}

pub fn trusted(window: &WebviewWindow) -> Result<()> {
    if window.label() == PICKER && window.url().is_ok_and(|url| is_packaged(&url)) {
        Ok(())
    } else {
        Err("Команда доступна только в окне подключения.")
    }
}

pub fn create_picker(app: &AppHandle) -> tauri::Result<()> {
    WebviewWindowBuilder::new(app, PICKER, WebviewUrl::App("index.html".into()))
        .title("Контур входа · Подключение")
        .incognito(cfg!(feature = "desktop-check"))
        .inner_size(540., 620.)
        .min_inner_size(430., 540.)
        .prevent_overflow()
        .center()
        .theme(Some(Theme::Dark))
        .background_color(Color(22, 24, 27, 255))
        .devtools(false)
        .general_autofill_enabled(false)
        .on_navigation(is_packaged)
        .on_permission_request(|_, _| PermissionResponse::Deny)
        .on_new_window(|_, _| NewWindowResponse::Deny)
        .on_download(|_, _| false)
        .build()?;
    Ok(())
}

fn focus(window: &WebviewWindow) -> Result<()> {
    let _ = window.unminimize();
    window
        .show()
        .and_then(|_| window.set_focus())
        .map_err(|_| WINDOW_ERROR)
}

pub fn picker(app: &AppHandle) {
    if let Some(window) = app.get_webview_window(PICKER) {
        let _ = focus(&window);
        let _ = window.eval("window.dispatchEvent(new Event('focus'))");
    }
}

fn safe_export(url: &Url, origin: &Url, file: &Path) -> bool {
    url.scheme() == "blob"
        && url.origin() == origin.origin()
        && matches!(
            file.extension().and_then(|s| s.to_str()),
            Some("txt" | "csv" | "json")
        )
}

pub fn workspace(
    app: &AppHandle,
    id: Uuid,
    env: Environment,
    role: usize,
    reload: bool,
) -> Result<()> {
    let label = format!("workspace-{id}-{role}");
    if let Some(window) = app.get_webview_window(&label) {
        if reload {
            env.verify(role)?;
            window
                .navigate(env.origins[role].clone())
                .map_err(|_| WINDOW_ERROR)?;
        }
        return focus(&window);
    }

    // The console was already checked when establishing the connection.
    if role != 0 || reload {
        env.verify(role)?;
    }
    let title = format!(
        "{} · {} · {}",
        TITLES[role],
        if env.remote {
            "Сервер"
        } else {
            "Локальный стенд"
        },
        env.label(role)
    );
    let nav = env.clone();
    let site = env.origins[role].clone();
    let app_nav = app.clone();
    let app_popup = app.clone();
    #[cfg(feature = "desktop-check")]
    let downloads = crate::probe::home().ok();
    #[cfg(not(feature = "desktop-check"))]
    let downloads = app.path().download_dir().ok();
    let mut profile = [0; 16];
    profile[0] = 1 + u8::from(env.remote);
    profile[1] = role as u8;
    let color = if role == 0 {
        Color(20, 22, 24, 255)
    } else {
        Color(250, 250, 248, 255)
    };
    let window = WebviewWindowBuilder::new(app, label, WebviewUrl::External(site.clone()))
        .title(&title)
        .inner_size(1340., 850.)
        .min_inner_size(760., 540.)
        .prevent_overflow()
        .center()
        .theme(Some(if role == 0 { Theme::Dark } else { Theme::Light }))
        .background_color(color)
        .devtools(false)
        .general_autofill_enabled(false)
        .disable_drag_drop_handler()
        .incognito(true)
        .profile_identifier(profile)
        .on_document_title_changed(move |window, _| {
            let _ = window.set_title(&title);
        })
        .on_permission_request(|_, _| PermissionResponse::Deny)
        .on_navigation(move |url| {
            if nav.navigation(role, url) {
                return true;
            }
            // WKWebView can ask for navigation approval before reporting target=_blank.
            if let Some(target) = nav.popup(url) {
                native_open(&app_nav, Some(id), target, false);
            }
            false
        })
        .on_new_window(move |url, _| {
            if let Some(target) = env.popup(&url) {
                native_open(&app_popup, Some(id), target, false);
            }
            NewWindowResponse::Deny
        })
        .on_download(move |_, event| match event {
            DownloadEvent::Requested { url, destination } => {
                if !safe_export(&url, &site, destination) {
                    return false;
                }
                let Some(downloads) = &downloads else {
                    return false;
                };
                let extension = destination.extension().unwrap().to_owned();
                let report = if role == 2 { "bureau" } else { "abm" };
                let suffix = Uuid::new_v4().simple().to_string();
                *destination = downloads
                    .join(format!("{report}-{}", &suffix[..12]))
                    .with_extension(extension);
                true
            }
            DownloadEvent::Finished { .. } => true,
            _ => false,
        })
        .build()
        .map_err(|_| WINDOW_ERROR)?;
    focus(&window)
}

pub fn menu(app: &AppHandle) -> tauri::Result<Menu<Wry>> {
    let system = SubmenuBuilder::new(app, "Контур входа")
        .about_with_text("О программе «Контур входа»", None)
        .separator()
        .hide_with_text("Скрыть приложение")
        .separator()
        .quit_with_text("Выйти")
        .build()?;
    let connect = SubmenuBuilder::new(app, "Подключение")
        .item(
            &MenuItemBuilder::with_id("picker", "Выбрать среду…")
                .accelerator("CmdOrCtrl+,")
                .build(app)?,
        )
        .separator()
        .text(ROLES[0], "Кабинет оператора")
        .text(ROLES[1], "Магазин «Модуль»")
        .text(ROLES[2], "Портал «Бюро»")
        .separator()
        .item(
            &MenuItemBuilder::with_id("retry", "Повторить подключение")
                .accelerator("CmdOrCtrl+R")
                .build(app)?,
        )
        .build()?;
    let editing = SubmenuBuilder::new(app, "Правка")
        .undo_with_text("Отменить")
        .redo_with_text("Повторить")
        .separator()
        .cut_with_text("Вырезать")
        .copy_with_text("Копировать")
        .paste_with_text("Вставить")
        .select_all_with_text("Выделить всё")
        .build()?;
    let windows = SubmenuBuilder::new(app, "Окно")
        .minimize_with_text("Свернуть")
        .close_window_with_text("Закрыть окно")
        .build()?;
    MenuBuilder::new(app)
        .items(&[&system, &connect, &editing, &windows])
        .build()
}

pub fn menu_event(app: &AppHandle, event: MenuEvent) {
    match event.id().as_ref() {
        "picker" => picker(app),
        "retry" => {
            let role = app
                .webview_windows()
                .iter()
                .find(|(_, w)| w.is_focused().unwrap_or(false))
                .and_then(|(label, _)| label.rsplit('-').next()?.parse().ok())
                .unwrap_or(0);
            native_open(app, None, role, true)
        }
        id => {
            if let Some(role) = ROLES.iter().position(|name| *name == id) {
                native_open(app, None, role, false)
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_a_packaged_page_controls_the_engine() {
        let url = if cfg!(windows) {
            "http://tauri.localhost/index.html"
        } else {
            "tauri://localhost/"
        };
        assert!(is_packaged(&Url::parse(url).unwrap()));
        for value in [
            "https://tauri.localhost/",
            "tauri://localhost/fake",
            "http://127.0.0.1:8740",
            "https://console.example.org",
        ] {
            assert!(!is_packaged(&Url::parse(value).unwrap()));
        }
    }

    #[test]
    fn downloads_are_limited_to_in_memory_reports_from_the_current_origin() {
        let origin = Url::parse("https://office.example.org/").unwrap();
        let blob = Url::parse("blob:https://office.example.org/a").unwrap();
        assert!(safe_export(&blob, &origin, Path::new("office.txt")));
        assert!(!safe_export(&blob, &origin, Path::new("office.exe")));
        assert!(!safe_export(&origin, &origin, Path::new("office.csv")));
        let other = Url::parse("blob:https://elsewhere.example.org/a").unwrap();
        assert!(!safe_export(&other, &origin, Path::new("office.txt")));
    }
}
