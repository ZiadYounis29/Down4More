package com.down4more.app;

import android.content.Intent;
import android.net.Uri;
import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

@CapacitorPlugin(name = "Down4MoreBridge")
public class Down4MoreBridgePlugin extends Plugin {
    private static final Pattern URL_PATTERN = Pattern.compile("https?://[^\\s<>\"']+");
    private static final List<String> pendingUrls = new ArrayList<>();
    private static Down4MoreBridgePlugin activeInstance;

    @Override
    public void load() {
        activeInstance = this;
        Intent intent = getActivity() != null ? getActivity().getIntent() : null;
        if (intent != null) {
            handleIncomingIntent(intent, false);
        }
    }

    public static void onNewActivityIntent(Intent intent) {
        if (intent == null) return;
        if (activeInstance != null) {
            activeInstance.handleIncomingIntent(intent, true);
        } else {
            List<String> extracted = extractUrlsFromIntent(intent);
            if (!extracted.isEmpty()) {
                synchronized (pendingUrls) {
                    pendingUrls.addAll(extracted);
                }
            }
        }
    }

    @PluginMethod
    public void setSystemBars(PluginCall call) {
        String bgColor = call.getString("bgColor", "#111418");
        boolean isDark = Boolean.TRUE.equals(call.getBoolean("dark", true));
        if (getActivity() instanceof MainActivity main) {
            main.applySystemBars(bgColor, isDark);
        }
        call.resolve();
    }

    @PluginMethod
    public void openWebView(PluginCall call) {
        if (getActivity() == null) {
            call.reject("Activity unavailable");
            return;
        }
        String site = call.getString("site", "youtube");
        int batchCount = call.getInt("batchCount", 0);
        Intent intent = new Intent(getActivity(), InAppBrowserActivity.class);
        intent.putExtra(InAppBrowserActivity.EXTRA_INITIAL_SITE, site);
        intent.putExtra(InAppBrowserActivity.EXTRA_BATCH_COUNT, batchCount);
        getActivity().startActivity(intent);
        call.resolve();
    }

    public static void emitWebViewSelection(String url, String mode) {
        if (activeInstance == null || url == null || url.isEmpty()) return;
        JSObject payload = new JSObject();
        payload.put("url", url);
        payload.put("mode", mode);
        activeInstance.notifyListeners("webViewSelection", payload);
    }

    @PluginMethod
    public void consumePendingShare(PluginCall call) {
        JSArray arr = new JSArray();
        synchronized (pendingUrls) {
            for (String url : pendingUrls) {
                arr.put(url);
            }
            pendingUrls.clear();
        }
        JSObject ret = new JSObject();
        ret.put("urls", arr);
        call.resolve(ret);
    }

    private void handleIncomingIntent(Intent intent, boolean notifyIfReady) {
        List<String> urls = extractUrlsFromIntent(intent);
        if (urls.isEmpty()) return;

        // Clear action so configuration changes don't re-trigger the same share
        intent.setAction(Intent.ACTION_MAIN);

        if (notifyIfReady) {
            JSArray arr = new JSArray();
            for (String url : urls) {
                arr.put(url);
            }
            JSObject payload = new JSObject();
            payload.put("urls", arr);
            notifyListeners("shareReceived", payload);
        } else {
            synchronized (pendingUrls) {
                pendingUrls.addAll(urls);
            }
        }
    }

    static List<String> extractUrlsFromIntent(Intent intent) {
        Set<String> found = new LinkedHashSet<>();
        String action = intent.getAction();
        if (Intent.ACTION_SEND.equals(action)) {
            extractFromText(intent.getStringExtra(Intent.EXTRA_TEXT), found);
            extractFromText(intent.getStringExtra(Intent.EXTRA_SUBJECT), found);
        } else if (Intent.ACTION_SEND_MULTIPLE.equals(action)) {
            ArrayList<String> list = intent.getStringArrayListExtra(Intent.EXTRA_TEXT);
            if (list != null) {
                for (String text : list) {
                    extractFromText(text, found);
                }
            }
        } else if (Intent.ACTION_VIEW.equals(action)) {
            Uri data = intent.getData();
            if (data != null && "downformore".equals(data.getScheme())) {
                String urlsParam = data.getQueryParameter("urls");
                String urlParam = data.getQueryParameter("url");
                if (urlsParam != null) {
                    for (String part : urlsParam.split(",")) {
                        extractFromText(part, found);
                    }
                }
                if (urlParam != null) {
                    extractFromText(urlParam, found);
                }
            }
        }
        return new ArrayList<>(found);
    }

    private static void extractFromText(String text, Set<String> out) {
        if (text == null || text.isEmpty()) return;
        Matcher matcher = URL_PATTERN.matcher(text);
        while (matcher.find()) {
            String url = matcher.group().replaceAll("[),.;!?]+$", "");
            if (!url.isEmpty()) {
                out.add(url);
            }
        }
    }
}
