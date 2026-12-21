"""Animated startup presentation for the desktop UI."""

from pathlib import Path

from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, QRect, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtGui import QColor, QMovie, QPainter
from PyQt6.QtWidgets import QApplication, QWidget


class StartupSplash(QWidget):
    about_to_finish = pyqtSignal()
    finished = pyqtSignal()

    def __init__(self, animation_path: Path):
        super().__init__(
            None,
            Qt.WindowType.SplashScreen
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        screen = QApplication.primaryScreen()
        if screen:
            self.setGeometry(screen.geometry())

        self._ending = False
        self._video_path = animation_path.with_suffix(".mp4")
        self._player = None
        self._video_widget = None
        self._using_video = False
        self._movie = QMovie(str(animation_path))
        self._movie.setCacheMode(QMovie.CacheMode.CacheNone)
        self._movie.frameChanged.connect(self._frame_changed)
        self._movie.error.connect(lambda *_: self.finish())
        if self._movie.isValid():
            self._movie.jumpToFrame(0)

        self._timeout = QTimer(self)
        self._timeout.setSingleShot(True)
        self._timeout.timeout.connect(self.finish)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setDuration(350)
        self._fade.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._fade.setEndValue(0.0)
        self._fade.finished.connect(self._complete)

    def start(self):
        """Play once after the main window has been constructed."""
        if self._ending:
            return
        self.show()
        self.raise_()
        self.activateWindow()
        self._timeout.start(8000)
        if self._start_video():
            return
        self._start_movie()

    def _start_movie(self):
        if not self._movie.isValid():
            self.finish()
            return
        self._timeout.start(8000)
        self._movie.start()

    def _start_video(self):
        if not self._video_path.is_file():
            return False
        try:
            from PyQt6.QtMultimedia import QMediaPlayer
            from PyQt6.QtMultimediaWidgets import QVideoWidget

            self._player = QMediaPlayer(self)
            self._video_widget = QVideoWidget(self)
            self._video_widget.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self._video_widget.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self._video_widget.setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
            self._video_widget.setGeometry(self.rect())
            self._player.setVideoOutput(self._video_widget)
            self._player.mediaStatusChanged.connect(self._video_status)
            self._player.errorOccurred.connect(lambda *_: self._video_fallback())
            self._using_video = True
            self._video_widget.show()
            self._player.setSource(QUrl.fromLocalFile(str(self._video_path.resolve())))
            self._player.play()
            QTimer.singleShot(2500, self._check_video_started)
            return True
        except (ImportError, RuntimeError):
            self._video_fallback()
            return self._using_video

    def _check_video_started(self):
        if self._using_video and self._player and self._player.position() == 0:
            self._video_fallback()

    def _video_status(self, status):
        if not self._using_video or self._ending:
            return
        from PyQt6.QtMultimedia import QMediaPlayer
        if status == QMediaPlayer.MediaStatus.EndOfMedia:
            self.finish()
        elif status == QMediaPlayer.MediaStatus.InvalidMedia:
            self._video_fallback()

    def _video_fallback(self):
        if self._ending:
            return
        self._using_video = False
        if self._video_widget:
            self._video_widget.hide()
        if self._player:
            self._player.stop()
        self._start_movie()

    def resizeEvent(self, event):
        if self._video_widget:
            self._video_widget.setGeometry(self.rect())
        super().resizeEvent(event)

    def _frame_changed(self, frame: int):
        self.update()
        count = self._movie.frameCount()
        if count > 0 and frame >= count - 1 and not self._ending:
            self._movie.setPaused(True)
            QTimer.singleShot(100, self.finish)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#020509"))
        frame = self._movie.currentPixmap()
        if not frame.isNull():
            size = frame.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            target = QRect(0, 0, size.width(), size.height())
            target.moveCenter(self.rect().center())
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawPixmap(target, frame)
        painter.end()

    def finish(self):
        if self._ending:
            return
        self._ending = True
        self._timeout.stop()
        if self._using_video:
            self._using_video = False
            if self._video_widget:
                self._video_widget.hide()
            if self._player:
                self._player.stop()
            if self._movie.isValid():
                self._movie.jumpToFrame(max(0, self._movie.frameCount() * 9 // 10))
        self._movie.stop()
        self.about_to_finish.emit()
        if self.isVisible():
            self._fade.setStartValue(self.windowOpacity())
            self._fade.start()
        else:
            self._complete()

    def _complete(self):
        self.hide()
        self.finished.emit()
        self.deleteLater()

    def mousePressEvent(self, event):
        self.finish()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.finish()
        else:
            super().keyPressEvent(event)
