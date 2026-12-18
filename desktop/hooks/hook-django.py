"""Use an explicit Django package list. The stock hook also looks for database files."""

from PyInstaller.utils.hooks import collect_data_files, collect_submodules


def include(name):
    return not any(part in {"test", "tests"} for part in name.split("."))


packages = (
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.db.backends.sqlite3",
    "django.db.migrations",
    "django.core.serializers",
    "django.middleware",
    "django.template",
    "django.templatetags",
    "django.views",
    "django.core.files",
    "django.core.cache",
    "django.core.mail",
    "django.contrib.messages",
    "django.core.management.commands",
    "django.forms",
)
hiddenimports = [mod for pkg in packages for mod in collect_submodules(pkg, filter=include)]
hiddenimports += [
    "django.core.management.commands.migrate",
    "django.core.management.commands.check",
    "django.core.management.commands.showmigrations",
    "django.contrib.sessions.management.commands.clearsessions",
    "django.core.cache.backends.locmem",
    "django.core.files.storage.filesystem",
    "django.core.mail.backends.smtp",
    "django.views.defaults",
    "django.views.csrf",
    "django.utils.log",
    "django.conf.locale.en",
    "django.conf.locale.ru",
]
datas = collect_data_files(
    "django",
    includes=[
        "contrib/auth/*.gz",
        "contrib/auth/templates/**",
        "forms/templates/**",
        "views/templates/**",
        "conf/locale/en/**",
        "conf/locale/ru/**",
    ],
)
