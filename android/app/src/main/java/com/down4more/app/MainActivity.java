package com.down4more.app;

import android.content.Intent;
import android.content.res.Configuration;
import android.graphics.Color;
import android.graphics.drawable.ColorDrawable;
import android.os.Bundle;
import android.os.Environment;
import android.view.Window;
import androidx.activity.EdgeToEdge;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsControllerCompat;
import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;
import com.getcapacitor.BridgeActivity;
import java.io.File;

public class MainActivity extends BridgeActivity {

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        startEmbeddedBackend();
        registerPlugin(Down4MoreBridgePlugin.class);
        super.onCreate(savedInstanceState);
        EdgeToEdge.enable(this);
        boolean night = (getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK)
            == Configuration.UI_MODE_NIGHT_YES;
        applySystemBars(night ? "#111418" : "#FDF0F0", night);
        if (getBridge() != null && getBridge().getWebView() != null) {
            getBridge().getWebView().getSettings().setMediaPlaybackRequiresUserGesture(false);
        }
    }

    public void applySystemBars(String hexColor, boolean isDark) {
        runOnUiThread(() -> {
            int color;
            try {
                color = Color.parseColor(hexColor);
            } catch (IllegalArgumentException e) {
                color = isDark ? Color.parseColor("#111418") : Color.parseColor("#FDF0F0");
            }
            Window window = getWindow();
            window.setBackgroundDrawable(new ColorDrawable(color));
            window.getDecorView().setBackgroundColor(color);
            window.setStatusBarColor(color);
            window.setNavigationBarColor(color);
            WindowInsetsControllerCompat controller =
                WindowCompat.getInsetsController(window, window.getDecorView());
            if (controller != null) {
                controller.setAppearanceLightStatusBars(!isDark);
                controller.setAppearanceLightNavigationBars(!isDark);
            }
            if (getBridge() != null && getBridge().getWebView() != null) {
                getBridge().getWebView().setBackgroundColor(color);
            }
        });
    }

    private void startEmbeddedBackend() {
        if (!Python.isStarted()) {
            Python.start(new AndroidPlatform(this));
        }
        File dbFile = new File(getFilesDir(), "down4more.db");
        File dlBase = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS);
        File dlDir = new File(dlBase != null ? dlBase : getFilesDir(), "Down4More");
        if (!dlDir.exists()) {
            dlDir.mkdirs();
        }
        Python py = Python.getInstance();
        py.getModule("android_server").callAttr(
            "start_server",
            dbFile.getAbsolutePath(),
            dlDir.getAbsolutePath(),
            getFilesDir().getAbsolutePath(),
            getApplicationInfo().nativeLibraryDir,
            8000
        );
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        Down4MoreBridgePlugin.onNewActivityIntent(intent);
    }
}
