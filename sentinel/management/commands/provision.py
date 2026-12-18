"""Create a console operator without exposing credentials in argv, env or logs."""

import getpass
import sys
import warnings

import pyotp
from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError, transaction

from sentinel import identity, rules
from sentinel.models import Profile, Setting, Trail


def prompt(label):
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass(label)


def onboard(name, scope, out):
    if settings.ROLE != "console":
        raise CommandError("Операторов можно создать только на узле анализа.")
    if not sys.stdin.isatty() or not out.isatty():
        raise CommandError("Требуется интерактивный терминал без перенаправления вывода.")
    username = identity.name(name)
    owner = scope == "all"
    if User.objects.filter(username=username).exists():
        raise CommandError("Такой логин уже занят.")
    if not owner and not User.objects.filter(is_active=True, is_superuser=True).exists():
        raise CommandError("Сначала создайте администратора с --scope all.")
    password = identity.strong(prompt("Пароль от 15 символов: "))
    if prompt("Повторите пароль: ") != password:
        raise CommandError("Пароли не совпадают.")
    secret = pyotp.random_base32()
    out.write("Внесите ключ в личный аутентификатор. Не сохраняйте экран и журнал терминала.")
    out.write(f"ABM console / {username} · TOTP, SHA-1, 6 цифр, 30 секунд")
    out.write(secret)
    tick = identity.match(secret, prompt("Новый одноразовый код: "))
    if tick is None:
        raise CommandError("Код не подошёл. Учётная запись не создана.")
    with transaction.atomic():
        Setting.objects.select_for_update().get_or_create(name="initialized")
        user = User.objects.create_user(
            username=username, password=password, is_staff=True, is_superuser=owner
        )
        Profile.objects.create(
            user=user,
            otp=identity.seal(secret),
            last_step=tick,
            extra={"sites": list(rules.SITES) if owner else [scope]},
        )
        Trail.objects.create(
            verb="operator_created", actor="provision", ref=username, note=f"scope={scope}, TOTP"
        )
    out.write("Готово. Для входа дождитесь следующего кода.")


class Command(BaseCommand):
    help = "Создать администратора (all) или оператора одного сайта с проверкой TOTP."

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("--scope", required=True, choices=["all", *rules.SITES])

    def handle(self, *args, **options):
        try:
            onboard(options["username"], options["scope"], self.stdout)
        except identity.Problem as exc:
            raise CommandError(str(exc)) from exc
        except IntegrityError as exc:
            raise CommandError("Ошибка создания. Проверьте, не занят ли логин.") from exc
        except (getpass.GetPassWarning, EOFError, KeyboardInterrupt) as exc:
            raise CommandError("Безопасный ввод прерван. Запись не создана.") from exc
