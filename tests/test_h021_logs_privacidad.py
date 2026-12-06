"""
tests/test_h021_logs_privacidad.py
===================================
Pruebas para H-021: Privacidad en logs.
Verifica que el texto del usuario no se registre en nivel INFO (solo metadatos)
y que solo aparezca si el nivel de logging se eleva a DEBUG.
"""
import logging
from unittest.mock import MagicMock, patch

from jinxas import percepcion


def test_escuchar_y_transcribir_no_expone_texto_en_info(caplog, monkeypatch):
    """En nivel INFO, la transcripción no debe registrar el texto dictado por el usuario."""
    texto_privado = "mi secreto confidencial 987654"

    fake_model = MagicMock()
    fake_model.transcribe.return_value = {
        "text": texto_privado,
        "segments": [{"no_speech_prob": 0.0, "avg_logprob": -0.1}],
    }
    monkeypatch.setattr(percepcion, "_MODELO_WHISPER_COMANDOS", fake_model)

    fake_audio = MagicMock()
    fake_audio.get_raw_data.return_value = b"\x00" * 3200
    fake_rec = MagicMock()
    fake_rec.listen.return_value = fake_audio

    with caplog.at_level(logging.INFO), \
         patch.object(percepcion, "_obtener_reconocedor_comandos", return_value=fake_rec), \
         patch("speech_recognition.Microphone"):

        resultado = percepcion.escuchar_y_transcribir(modelo=fake_model)
        assert resultado == texto_privado

        # Validar logs INFO: contiene metadatos de longitud pero no el texto privado
        assert texto_privado not in caplog.text
        assert "Texto reconocido (" in caplog.text


def test_escuchar_y_transcribir_registra_texto_en_debug(caplog, monkeypatch):
    """En nivel DEBUG, la transcripción sí incluye el texto para diagnóstico."""
    texto_privado = "mi secreto confidencial 987654"

    fake_model = MagicMock()
    fake_model.transcribe.return_value = {
        "text": texto_privado,
        "segments": [{"no_speech_prob": 0.0, "avg_logprob": -0.1}],
    }
    monkeypatch.setattr(percepcion, "_MODELO_WHISPER_COMANDOS", fake_model)

    fake_audio = MagicMock()
    fake_audio.get_raw_data.return_value = b"\x00" * 3200
    fake_rec = MagicMock()
    fake_rec.listen.return_value = fake_audio

    with caplog.at_level(logging.DEBUG), \
         patch.object(percepcion, "_obtener_reconocedor_comandos", return_value=fake_rec), \
         patch("speech_recognition.Microphone"):

        resultado = percepcion.escuchar_y_transcribir(modelo=fake_model)
        assert resultado == texto_privado

        # Validar logs DEBUG: sí contiene el texto
        assert texto_privado in caplog.text


def test_wakeword_log_no_expone_texto_en_info(caplog, monkeypatch):
    """esperar_palabra_activacion real no expone el texto detectado en nivel INFO y sí en DEBUG."""
    frase_privada = "jinx activar secreto 4455"
    fake_model = MagicMock()
    fake_model.transcribe.return_value = {"text": frase_privada}

    fake_audio = MagicMock()
    fake_audio.get_raw_data.return_value = b"\x00" * 3200
    fake_rec = MagicMock()
    fake_rec.energy_threshold = 300.0
    fake_rec.listen.return_value = fake_audio

    monkeypatch.setattr(percepcion, "_MODELO_CENTINELA", fake_model)
    monkeypatch.setattr(percepcion, "_RECOGNIZER", fake_rec)

    with caplog.at_level(logging.INFO), patch("speech_recognition.Microphone"):
        assert percepcion.esperar_palabra_activacion() is True

    assert frase_privada not in caplog.text
    assert "¡Palabra de activación detectada con éxito!" in caplog.text

    caplog.clear()
    with caplog.at_level(logging.DEBUG), patch("speech_recognition.Microphone"):
        assert percepcion.esperar_palabra_activacion() is True

    assert frase_privada in caplog.text
