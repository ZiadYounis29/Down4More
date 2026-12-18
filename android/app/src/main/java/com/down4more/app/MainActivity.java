package com.down4more.app;

import android.content.Intent;
import android.os.Bundle;
import android.os.Environment;
import androidx.activity.EdgeToEdge;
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
