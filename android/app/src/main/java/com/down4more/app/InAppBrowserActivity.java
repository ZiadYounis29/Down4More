package com.down4more.app;

import android.annotation.SuppressLint;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.net.Uri;
import android.os.Bundle;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import androidx.activity.OnBackPressedCallback;
import androidx.appcompat.app.AppCompatActivity;
import androidx.core.view.ViewCompat;
import androidx.core.view.WindowInsetsCompat;
import java.util.regex.Pattern;

public class InAppBrowserActivity extends AppCompatActivity {
    public static final String EXTRA_INITIAL_SITE = "initialSite";
    public static final String EXTRA_BATCH_COUNT = "batchCount";

    private static final String YOUTUBE_URL = "https://m.youtube.com";
    private static final String YT_MUSIC_URL = "https://music.youtube.com";
    private static final Pattern SELECTABLE_URL = Pattern.compile(
        "(youtube\\.com/(watch\\?v=|shorts/|playlist\\?list=)|youtu\\.be/|music\\.youtube\\.com/(watch\\?v=|playlist\\?list=|browse/MPREb_))"
    );

    private static final int BG_COLOR = Color.parseColor("#111418");
    private static final int SURFACE_COLOR = Color.parseColor("#1A1F26");
    private static final int BORDER_COLOR = Color.parseColor("#323842");
    private static final int TEXT_COLOR = Color.parseColor("#E6EAF0");
    private static final int MUTED_COLOR = Color.parseColor("#9AA5B4");
    private static final int PRIMARY_COLOR = Color.parseColor("#5EC8FF");
    private static final int ACCENT_COLOR = Color.parseColor("#FF5C6C");
    private static final int ACCENT_FG = Color.parseColor("#1E0508");

    private WebView webView;
    private ProgressBar progressBar;
    private Button ytTabBtn;
    private Button ytmTabBtn;
    private Button batchBtn;
    private Button downloadBtn;
    private TextView urlStatusView;

    private boolean isMusicActive = false;
    private String currentUrl = YOUTUBE_URL;
    private int batchCount = 0;

    @SuppressLint("SetJavaScriptEnabled")
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        String initialSite = getIntent().getStringExtra(EXTRA_INITIAL_SITE);
        isMusicActive = "music".equalsIgnoreCase(initialSite);
        batchCount = getIntent().getIntExtra(EXTRA_BATCH_COUNT, 0);
        currentUrl = isMusicActive ? YT_MUSIC_URL : YOUTUBE_URL;

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(BG_COLOR);
        root.setLayoutParams(new ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.MATCH_PARENT
        ));

        ViewCompat.setOnApplyWindowInsetsListener(root, (v, insets) -> {
            var bars = insets.getInsets(WindowInsetsCompat.Type.systemBars());
            v.setPadding(bars.left, bars.top, bars.right, bars.bottom);
            return insets;
        });

        // Top Bar: Close | [YouTube | YT Music] | Back
        LinearLayout topBar = new LinearLayout(this);
        topBar.setOrientation(LinearLayout.HORIZONTAL);
        topBar.setGravity(Gravity.CENTER_VERTICAL);
        topBar.setBackgroundColor(SURFACE_COLOR);
        int padH = dp(10);
        int padV = dp(8);
        topBar.setPadding(padH, padV, padH, padV);

        Button closeBtn = makeIconButton("✕");
        closeBtn.setOnClickListener(v -> finish());
        topBar.addView(closeBtn);

        LinearLayout switcher = new LinearLayout(this);
        switcher.setOrientation(LinearLayout.HORIZONTAL);
        switcher.setBackground(makeRoundedBg(BG_COLOR, BORDER_COLOR, dp(999)));
        switcher.setPadding(dp(3), dp(3), dp(3), dp(3));
        LinearLayout.LayoutParams switcherParams = new LinearLayout.LayoutParams(
            0,
            ViewGroup.LayoutParams.WRAP_CONTENT,
            1f
        );
        switcherParams.setMargins(dp(8), 0, dp(8), 0);
        switcher.setLayoutParams(switcherParams);

        ytTabBtn = makeTabButton("YouTube");
        ytmTabBtn = makeTabButton("YT Music");
        ytTabBtn.setOnClickListener(v -> switchSite(false));
        ytmTabBtn.setOnClickListener(v -> switchSite(true));
        switcher.addView(ytTabBtn);
        switcher.addView(ytmTabBtn);
        topBar.addView(switcher);

        Button backBtn = makeIconButton("‹");
        backBtn.setOnClickListener(v -> {
            if (webView.canGoBack()) {
                webView.goBack();
            } else {
                finish();
            }
        });
        topBar.addView(backBtn);

        root.addView(topBar);

        progressBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progressBar.setMax(100);
        progressBar.setLayoutParams(new LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT,
            dp(3)
        ));
        progressBar.setVisibility(View.GONE);
        root.addView(progressBar);

        webView = new WebView(this);
        webView.setLayoutParams(new LinearLayout.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT,
            0,
            1f
        ));
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setUseWideViewPort(true);
        settings.setLoadWithOverviewMode(true);

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onProgressChanged(WebView view, int newProgress) {
                if (newProgress >= 100) {
                    progressBar.setVisibility(View.GONE);
                } else {
                    progressBar.setVisibility(View.VISIBLE);
                    progressBar.setProgress(newProgress);
                }
            }
        });

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                if (uri == null) return false;
                String scheme = uri.getScheme();
                if (!"http".equalsIgnoreCase(scheme) && !"https".equalsIgnoreCase(scheme)) {
                    // Block intent:// / vnd.youtube:// app-redirect prompts inside the WebView
                    return true;
                }
                return false;
            }

            @Override
            public void doUpdateVisitedHistory(WebView view, String url, boolean isReload) {
                super.doUpdateVisitedHistory(view, url, isReload);
                onUrlChanged(url);
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                super.onPageFinished(view, url);
                onUrlChanged(url);
            }
        });

        root.addView(webView);

        // Bottom Action Bar
        LinearLayout bottomBar = new LinearLayout(this);
        bottomBar.setOrientation(LinearLayout.VERTICAL);
        bottomBar.setBackgroundColor(SURFACE_COLOR);
        bottomBar.setPadding(dp(12), dp(8), dp(12), dp(10));

        urlStatusView = new TextView(this);
        urlStatusView.setTextSize(TypedValue.COMPLEX_UNIT_SP, 12);
        urlStatusView.setTextColor(MUTED_COLOR);
        urlStatusView.setSingleLine(true);
        urlStatusView.setEllipsize(TextUtils.TruncateAt.MIDDLE);
        urlStatusView.setPadding(0, 0, 0, dp(8));
        bottomBar.addView(urlStatusView);

        LinearLayout actionRow = new LinearLayout(this);
        actionRow.setOrientation(LinearLayout.HORIZONTAL);
        actionRow.setGravity(Gravity.CENTER_VERTICAL);

        batchBtn = new Button(this);
        batchBtn.setAllCaps(false);
        batchBtn.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        batchBtn.setTypeface(null, Typeface.BOLD);
        LinearLayout.LayoutParams batchParams = new LinearLayout.LayoutParams(
            0,
            dp(44),
            1f
        );
        batchParams.setMargins(0, 0, dp(8), 0);
        batchBtn.setLayoutParams(batchParams);
        batchBtn.setOnClickListener(v -> {
            if (!isSelectable(currentUrl)) return;
            batchCount++;
            Down4MoreBridgePlugin.emitWebViewSelection(currentUrl, "batch");
            updateActionState();
        });

        downloadBtn = new Button(this);
        downloadBtn.setAllCaps(false);
        downloadBtn.setText("Download");
        downloadBtn.setTextSize(TypedValue.COMPLEX_UNIT_SP, 14);
        downloadBtn.setTypeface(null, Typeface.BOLD);
        downloadBtn.setLayoutParams(new LinearLayout.LayoutParams(
            0,
            dp(44),
            1f
        ));
        downloadBtn.setOnClickListener(v -> {
            if (!isSelectable(currentUrl)) return;
            Down4MoreBridgePlugin.emitWebViewSelection(currentUrl, "download");
            finish();
        });

        actionRow.addView(batchBtn);
        actionRow.addView(downloadBtn);
        bottomBar.addView(actionRow);
        root.addView(bottomBar);

        setContentView(root);

        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override
            public void handleOnBackPressed() {
                if (webView.canGoBack()) {
                    webView.goBack();
                } else {
                    finish();
                }
            }
        });

        updateSwitcherUi();
        updateActionState();
        webView.loadUrl(currentUrl);
    }

    private void switchSite(boolean music) {
        if (isMusicActive == music) return;
        isMusicActive = music;
        updateSwitcherUi();
        String target = music ? YT_MUSIC_URL : YOUTUBE_URL;
        onUrlChanged(target);
        webView.loadUrl(target);
    }

    private void onUrlChanged(String url) {
        if (url == null || url.isEmpty()) return;
        currentUrl = url;
        if (url.contains("music.youtube.com") && !isMusicActive) {
            isMusicActive = true;
            updateSwitcherUi();
        } else if (url.contains("youtube.com") && !url.contains("music.youtube.com") && isMusicActive) {
            isMusicActive = false;
            updateSwitcherUi();
        }
        updateActionState();
    }

    private void updateSwitcherUi() {
        ytTabBtn.setBackground(makeRoundedBg(isMusicActive ? Color.TRANSPARENT : PRIMARY_COLOR, Color.TRANSPARENT, dp(999)));
        ytTabBtn.setTextColor(isMusicActive ? MUTED_COLOR : BG_COLOR);

        ytmTabBtn.setBackground(makeRoundedBg(isMusicActive ? ACCENT_COLOR : Color.TRANSPARENT, Color.TRANSPARENT, dp(999)));
        ytmTabBtn.setTextColor(isMusicActive ? ACCENT_FG : MUTED_COLOR);
    }

    private void updateActionState() {
        boolean selectable = isSelectable(currentUrl);
        batchBtn.setText(batchCount > 0 ? "+ Batch (" + batchCount + ")" : "+ Batch");
        batchBtn.setEnabled(selectable);
        downloadBtn.setEnabled(selectable);

        batchBtn.setBackground(makeRoundedBg(Color.TRANSPARENT, PRIMARY_COLOR, dp(12)));
        batchBtn.setTextColor(PRIMARY_COLOR);
        batchBtn.setAlpha(selectable ? 1f : 0.4f);

        downloadBtn.setBackground(makeRoundedBg(ACCENT_COLOR, Color.TRANSPARENT, dp(12)));
        downloadBtn.setTextColor(ACCENT_FG);
        downloadBtn.setAlpha(selectable ? 1f : 0.4f);

        if (selectable) {
            urlStatusView.setText("Ready: " + currentUrl);
            urlStatusView.setTextColor(PRIMARY_COLOR);
        } else {
            urlStatusView.setText(isMusicActive
                ? "Select a song, album, or playlist in YT Music"
                : "Select a video, short, or playlist in YouTube");
            urlStatusView.setTextColor(MUTED_COLOR);
        }
    }

    private static boolean isSelectable(String url) {
        return url != null && SELECTABLE_URL.matcher(url).find();
    }

    private Button makeIconButton(String label) {
        Button btn = new Button(this);
        btn.setText(label);
        btn.setTextSize(TypedValue.COMPLEX_UNIT_SP, 18);
        btn.setTextColor(TEXT_COLOR);
        btn.setBackground(makeRoundedBg(BG_COLOR, BORDER_COLOR, dp(10)));
        btn.setPadding(0, 0, 0, 0);
        btn.setLayoutParams(new LinearLayout.LayoutParams(dp(38), dp(36)));
        return btn;
    }

    private Button makeTabButton(String label) {
        Button btn = new Button(this);
        btn.setText(label);
        btn.setAllCaps(false);
        btn.setTextSize(TypedValue.COMPLEX_UNIT_SP, 13);
        btn.setTypeface(null, Typeface.BOLD);
        btn.setPadding(dp(8), 0, dp(8), 0);
        btn.setLayoutParams(new LinearLayout.LayoutParams(0, dp(32), 1f));
        return btn;
    }

    private GradientDrawable makeRoundedBg(int fill, int stroke, int radiusPx) {
        GradientDrawable d = new GradientDrawable();
        d.setColor(fill);
        d.setCornerRadius(radiusPx);
        if (stroke != Color.TRANSPARENT) {
            d.setStroke(dp(1), stroke);
        }
        return d;
    }

    private int dp(int value) {
        return Math.round(TypedValue.applyDimension(
            TypedValue.COMPLEX_UNIT_DIP,
            value,
            getResources().getDisplayMetrics()
        ));
    }
}
