package com.hee.cremaup;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.BatteryManager;
import android.provider.Settings;
import android.content.SharedPreferences;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.net.wifi.WifiManager;
import android.os.Bundle;
import android.os.Handler;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.EditText;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/** 위: 크레마 자체 시계(1분마다 글자만 갱신). 아래: 홈서버가 만든 PNG(30분마다). */
public class MainActivity extends Activity {
    static final String DEFAULT_URL = "http://192.168.50.243/local/crema.png";
    static final long OK_INTERVAL_MS = 30 * 60 * 1000L;
    static final long RETRY_MS = 60 * 1000L; // 부팅 직후 Wi-Fi가 아직 안 붙었을 때 대비

    final Handler handler = new Handler();
    final SimpleDateFormat timeFmt = new SimpleDateFormat("HH:mm", Locale.KOREA);
    final SimpleDateFormat dateFmt = new SimpleDateFormat("M월 d일 EEEE", Locale.KOREA);
    TextView clock, date, status;
    String fetchMsg = "";
    int battery = -1;
    ImageView image;
    SharedPreferences prefs;
    WifiManager.WifiLock wifiLock;
    boolean loading; // UI 스레드에서만 읽고 씀

    final Runnable tick = new Runnable() {
        public void run() {
            Date now = new Date();
            clock.setText(timeFmt.format(now));
            date.setText(dateFmt.format(now));
            // 배터리는 따로 리시버를 두지 않고 1분마다 마지막 방송값만 읽는다
            Intent b = registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
            int pct = b == null ? -1 : b.getIntExtra(BatteryManager.EXTRA_LEVEL, 0) * 100 / Math.max(1, b.getIntExtra(BatteryManager.EXTRA_SCALE, 100));
            if (pct != battery) { battery = pct; showStatus(); }
            handler.postDelayed(this, 60000 - System.currentTimeMillis() % 60000);
        }
    };

    final Runnable fetch = new Runnable() {
        public void run() {
            if (loading) return;
            loading = true;
            final String url = prefs.getString("url", DEFAULT_URL);
            new Thread(new Runnable() {
                public void run() { download(url); }
            }).start();
        }
    };

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        prefs = getPreferences(MODE_PRIVATE);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.WHITE);
        clock = text(110, true);
        date = text(28, false);
        status = text(12, false);
        status.setTextColor(Color.GRAY);
        image = new ImageView(this);
        image.setScaleType(ImageView.ScaleType.FIT_CENTER);
        root.addView(clock);
        root.addView(date);
        root.addView(image, new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f));
        root.addView(status);
        root.setOnLongClickListener(new View.OnLongClickListener() {
            public boolean onLongClick(View v) { showMenu(); return true; }
        });
        image.setOnLongClickListener(new View.OnLongClickListener() {
            public boolean onLongClick(View v) { showMenu(); return true; }
        });
        setContentView(root);

        wifiLock = ((WifiManager) getApplicationContext().getSystemService(WIFI_SERVICE))
                .createWifiLock(WifiManager.WIFI_MODE_FULL, "crema-up");
        wifiLock.acquire();
        handler.post(tick);
        handler.post(fetch);
    }

    @Override
    protected void onDestroy() {
        handler.removeCallbacksAndMessages(null);
        if (wifiLock.isHeld()) wifiLock.release();
        super.onDestroy();
    }

    TextView text(float sp, boolean bold) {
        TextView t = new TextView(this);
        t.setTextSize(sp);
        t.setTextColor(Color.BLACK);
        t.setGravity(Gravity.CENTER_HORIZONTAL);
        if (bold) t.setTypeface(null, android.graphics.Typeface.BOLD);
        t.setLayoutParams(new LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        return t;
    }

    void showStatus() {
        status.setText((battery >= 0 ? "배터리 " + battery + "% · " : "") + fetchMsg);
    }

    void download(String url) {
        Bitmap bmp = null;
        String error = null;
        HttpURLConnection c = null;
        try {
            // 캐시된 예전 그림을 받지 않도록 매번 다른 주소로 요청
            String u = url + (url.contains("?") ? "&" : "?") + "t=" + System.currentTimeMillis();
            c = (HttpURLConnection) new URL(u).openConnection();
            c.setConnectTimeout(15000);
            c.setReadTimeout(30000);
            c.setUseCaches(false);
            if (c.getResponseCode() != 200) throw new IOException("HTTP " + c.getResponseCode());
            InputStream in = c.getInputStream();
            try { bmp = BitmapFactory.decodeStream(in); } finally { in.close(); }
            if (bmp == null) throw new IOException("이미지가 아님");
        } catch (Exception e) {
            error = e.getClass().getSimpleName() + ": " + e.getMessage();
        } finally {
            if (c != null) c.disconnect();
        }
        final Bitmap b = bmp;
        final String err = error;
        runOnUiThread(new Runnable() {
            public void run() {
                loading = false;
                String now = timeFmt.format(new Date());
                if (b != null) image.setImageBitmap(b); // 실패하면 이전 그림 유지
                fetchMsg = err == null ? "갱신 " + now : "실패 " + now + " · " + err;
                showStatus();
                handler.removeCallbacks(fetch);
                handler.postDelayed(fetch, err == null ? OK_INTERVAL_MS : RETRY_MS);
            }
        });
    }

    // 홈 화면으로 쓰면 뒤로가기로 나갈 곳이 없으므로 무시. 나가기는 길게 눌러 메뉴에서.
    @Override
    public void onBackPressed() { }

    void showMenu() {
        new AlertDialog.Builder(this)
                .setItems(new String[]{"이미지 주소 바꾸기", "설정 열기", "홈 화면 다시 고르기 (크레마 기본 홈으로)"},
                        new DialogInterface.OnClickListener() {
                            public void onClick(DialogInterface d, int which) {
                                if (which == 0) editUrl();
                                else if (which == 1) startActivity(new Intent(Settings.ACTION_SETTINGS));
                                else {
                                    // 기본 홈 지정을 풀고 홈 선택 창을 다시 띄움
                                    getPackageManager().clearPackagePreferredActivities(getPackageName());
                                    startActivity(new Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_HOME)
                                            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
                                }
                            }
                        })
                .show();
    }

    void editUrl() {
        final EditText input = new EditText(this);
        input.setText(prefs.getString("url", DEFAULT_URL));
        new AlertDialog.Builder(this)
                .setTitle("이미지 주소")
                .setView(input)
                .setPositiveButton("저장", new DialogInterface.OnClickListener() {
                    public void onClick(DialogInterface d, int w) {
                        prefs.edit().putString("url", input.getText().toString().trim()).commit();
                        handler.removeCallbacks(fetch);
                        handler.post(fetch);
                    }
                })
                .setNegativeButton("취소", null)
                .show();
    }
}
