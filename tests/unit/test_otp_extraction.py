"""Pruebas unitarias exhaustivas de extracción OTP y rechazo de falsos positivos."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from modules.otp_reader import diagnose_otp_extraction, extract_otp_code


class OtpExtractionUnitTests(unittest.TestCase):
    def test_true_positives(self) -> None:
        cases = [
            ("Google", "G-918273 is your Google verification code.", "918273"),
            ("Microsoft", "Your Microsoft single-use code is 819204", "819204"),
            ("Instagram", "482910 is your Instagram code. Don't share it.", "482910"),
            ("Security", "Your login code is 482910", "482910"),
            ("Security 2FA code: AB123C", "", "AB123C"),
            ("Verify", "Use 739104 to verify your account", "739104"),
            ("Verificar", "Usa 512839 para verificar tu identidad", "512839"),
            ("BBVA", "Tu NIP dinámico es 482910", "482910"),
            ("Verificación", "Tu código es 482\u00a0910", "482910"),
            ("Confirmación de acceso (no-reply@example.com)", "Tu código de acceso es 482-910", "482910"),
            ("Verificación en 2 pasos", "Tu código temporal de autenticación es 739104", "739104"),
            ("Banco", "Cuenta terminada en 4512. Tu código de verificación es 839201", "839201"),
            (
                "BBVA",
                "Para autorizar tu transferencia, tu código de verificación es 482910. Válido por 5 minutos.",
                "482910",
            ),
            (
                "Aviso de seguridad",
                "Notificación de seguridad de tu cuenta corporativa en línea — "
                "alguien solicitó iniciar sesión desde un nuevo navegador en Windows 11. "
                "Código temporal: 604821",
                "604821",
            ),
            ("Banco", "Tu PIN de seguridad: 4829", "4829"),
            ("Security code", "Use passcode 12 34 56 to sign in", "123456"),
            ("Banco", "Código de pago: 482910", "482910"),
            ("GitHub", "Your 2FA OTP is 73910428", "73910428"),
        ]
        for title, body, expected in cases:
            with self.subTest(title=title, body=body):
                got, reason = diagnose_otp_extraction(title, body)
                self.assertEqual(got, expected, f"Expected {expected}, got {got} ({reason})")

    def test_false_positives_rejected(self) -> None:
        cases = [
            ("Compra aprobada", "Tu compra de $1,500.00 MXN fue confirmada. Folio 482910"),
            ("Cargo a tu tarjeta", "Se realizó un cargo de $890.00 en Amazon. Referencia 918273"),
            ("Suscripción renovada", "Tu suscripción mensual se renovó por $199 MXN. Recibo 739104"),
            ("Pedido confirmado", "Tu pedido #482910 ha sido confirmado y será enviado pronto."),
            ("Paquete en camino", "Tu paquete 839201 llegará mañana a las 14:30."),
            ("Envío", "Pedido #849201 en camino"),
            ("Factura electrónica", "Tu factura 604821 está disponible para descarga."),
            ("Order confirmed", "Order confirmed! Confirmation number: 482910"),
            ("Delivery update", "Your delivery is scheduled. Package 918273"),
            ("Nuevo inicio de sesión detectado", "Se detectó un nuevo inicio de sesión desde Windows 11 IP 192.168.1.100"),
            ("New sign-in detected", "New sign-in from Chrome on Windows. Device ID1234 at 14:30"),
            ("Contraseña cambiada", "Tu contraseña fue cambiada correctamente. Referencia 512839"),
            ("Password changed", "Your password was updated. Request 482910"),
            ("Release", "Version 4330 SHA256 1080P RTX4090 WIN11 UTF8 TLS13"),
            ("Código postal", "Actualiza tu código postal 37000 en tu perfil."),
            ("Address", "Update your zip code 90210"),
            ("Offer", "Use promo code 2026 today"),
            ("Cupon", "Código de descuento 5000 en tu próxima compra"),
            ("Support", "Error code 4040 occurred. HTTP404"),
            ("Resumen", "Fecha 12/04/2026 estado de cuenta"),
            ("Fecha", "Cita programada 12-04-26 para verificación"),
            ("Soporte", "Tel: 55123456 para aclaraciones"),
            ("WhatsApp", "Te marco al 55 1234 5678 para confirmar"),
            ("Sistema", "Verificación completa: 2048 MB libres, 144 Hz, 1000 ms"),
            ("Transferencia realizada", "BBVA — Folio de operación: 839201. Número de autorización: 482910. Referencia numérica: 1234567. Cuenta destino ****4829. Clave de rastreo: 20261222-482910-BBVA. Por tu seguridad conserva este comprobante."),
            ("Aviso de transferencia", "Recibiste una transferencia de $2,500.00 MXN • Confirmación de movimiento 918273"),
            ("Wire transfer completed", "Confirmation number: 739104 • Transaction ID: 551122 • Ending in ****4829"),
            ("Reserva", "Tu reservación de vuelo 4829 asiento 14A confirmada"),
            ("GitHub", "Se hizo merge en PR #4829 commit 1234a"),
            ("Alfanumérico suelto", "Verifica ID1234 o REF5678 o ORD9876 en el portal"),
            ("Booking code", "Your booking code 482910 is confirmed for flight 1234"),
            ("Email", "Contacta a usuario 1234@ejemplo.com para verificar"),
            ("Dominio", "Visita 1234.com para verificar tu cuenta"),
            ("Año suelto", "Verificación anual 2026 completada"),
        ]
        for title, body in cases:
            with self.subTest(title=title, body=body):
                code, reason = diagnose_otp_extraction(title, body)
                self.assertIsNone(code, f"False positive {code!r} in ({title!r}, {body!r}): {reason}")

    def test_extract_otp_code_helper(self) -> None:
        self.assertEqual(extract_otp_code("2FA", "Tu código OTP es 654321"), "654321")
        self.assertIsNone(extract_otp_code("Compra", "Total $1,299.00 MXN aprobado"))

    def test_modular_otp_package_and_win32_common(self) -> None:
        from app.services.win32_common import (
            GUID,
            INVALID_HANDLE_VALUE,
            LUID,
            PROCESSENTRY32W,
            is_valid_handle,
            make_guid,
        )
        from modules import otp_reader
        from modules.otp import clipboard_win32, extractor, imap_watcher, input_automation

        g1 = GUID.from_str("374de290-123f-4565-9164-39c4925e467b")
        g2 = make_guid(0x374DE290, 0x123F, 0x4565, "916439C4925E467B")
        self.assertEqual(bytes(g1), bytes(g2))
        self.assertFalse(is_valid_handle(None))
        self.assertFalse(is_valid_handle(0))
        self.assertFalse(is_valid_handle(INVALID_HANDLE_VALUE))
        self.assertTrue(is_valid_handle(42))
        self.assertGreater(len(PROCESSENTRY32W._fields_), 0)
        self.assertEqual(len(LUID._fields_), 2)

        # Submódulos puros y fachada compatible apuntan a las mismas implementaciones
        self.assertIs(otp_reader.extract_otp_code, extractor.extract_otp_code)
        self.assertIs(otp_reader.diagnose_otp_extraction, extractor.diagnose_otp_extraction)
        self.assertIs(
            otp_reader.is_clipboard_excluded_from_monitor,
            clipboard_win32.is_clipboard_excluded_from_monitor,
        )
        self.assertIs(otp_reader.send_ctrl_v_win32, input_automation.send_ctrl_v_win32)
        self.assertIs(otp_reader.ImapOtpWatcher, imap_watcher.ImapOtpWatcher)
        self.assertEqual(extractor.extract_otp_code("Seguridad", "Tu OTP es 246810"), "246810")
        self.assertTrue(len(clipboard_win32.CLIPBOARD_EXCLUSION_FORMATS) == 3)


if __name__ == "__main__":
    unittest.main()
