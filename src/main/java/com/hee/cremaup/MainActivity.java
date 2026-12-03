package com.hee.cremaup;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.BatteryManager;
import android.provider.Settings;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.net.Uri;
import android.os.Environment;
import android.widget.Toast;
import java.io.File;
import java.io.FileOutputStream;
import java.io.OutputStream;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.net.wifi.WifiInfo;
import android.net.wifi.WifiManager;
import android.os.Bundle;
import android.os.Handler;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.MotionEvent;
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
    boolean charging;
    int wifi = -2; // -2 모름, -1 끊김, 0~4 신호 세기
    static final String[] WIFI_WORD = {"매우 약함", "약함", "보통", "좋음", "아주 좋음"};
    ImageView image;
    SharedPreferences prefs;
    WifiManager.WifiLock wifiLock;
    boolean loading; // UI 스레드에서만 읽고 씀
    // 0 메인(시계 + 날씨 + 준비물 한 줄), 1 상세: 학교 알림장(하이클래스) + 유치원 알림(키즈노트+소식지),
    // 2 오늘·내일 식단, 3 학교(급식·학사일정, 나이스).
    // 서버 파일: crema.png, crema_kidsnote.png, crema_menu.png, crema_school.png (못 받은 그림은 "준비 중"으로 보인다)
    // 오른쪽 버튼(오른쪽 1/3 탭)은 다음 페이지, 왼쪽 버튼(왼쪽 1/3 탭)은 이전 페이지. 3분 지나면 메인으로.
    // 시계·날짜는 메인에서만 보인다. 다른 페이지는 그림이 화면을 거의 다 쓴다(서버도 그 크기 758×980으로 그린다).
    static final String[] PAGE_SUFFIX = {"", "_kidsnote", "_menu", "_school"};
    static final long BACK_HOME_MS = 3 * 60 * 1000L;
    final Bitmap[] pics = new Bitmap[PAGE_SUFFIX.length];
    int page = 0;
    float touchX;
    static final long LIGHT_MS = 60 * 1000L;
    boolean lightOn, visible;
    int updateCode = -1; // 서버 APK의 versionCode

    final Runnable lightOff = new Runnable() {
        public void run() { setLight(false); }
    };

    final Runnable backHome = new Runnable() {
        public void run() { showPage(0); }
    };

    final Runnable tick = new Runnable() {
        public void run() {
            Date now = new Date();
            clock.setText(timeFmt.format(now));
            date.setText(dateFmt.format(now));
            // 배터리·와이파이는 따로 리시버를 두지 않고 1분마다 현재 값만 읽는다
            Intent b = registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
            int pct = b == null ? -1 : b.getIntExtra(BatteryManager.EXTRA_LEVEL, 0) * 100 / Math.max(1, b.getIntExtra(BatteryManager.EXTRA_SCALE, 100));
            boolean chg = b != null && b.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0;
            int w = wifiLevel();
            if (pct != battery || chg != charging || w != wifi) { battery = pct; charging = chg; wifi = w; showStatus(); }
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
        // 물리 버튼이 안 먹을 때를 대비해 화면 왼쪽/오른쪽 1/3 탭도 같은 동작
        image.setOnTouchListener(new View.OnTouchListener() {
            public boolean onTouch(View v, MotionEvent e) {
                if (e.getAction() == MotionEvent.ACTION_DOWN) touchX = e.getX();
                return false;
            }
        });
        image.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                float w = v.getWidth();
                if (touchX < w / 3) step(-1);
                else if (touchX > w * 2 / 3) step(1);
            }
        });
        setContentView(root);

        wifiLock = ((WifiManager) getApplicationContext().getSystemService(WIFI_SERVICE))
                .createWifiLock(WifiManager.WIFI_MODE_FULL, "crema-up");
        wifiLock.acquire();
        setLight(false);
        handler.post(tick);
        handler.post(fetch);
    }

    @Override
    protected void onResume() { super.onResume(); visible = true; }

    @Override
    protected void onStop() { visible = false; super.onStop(); }

    // 홈 화면으로 지정돼 있으면 홈 버튼마다 여기로 온다. 다른 앱에서 돌아온 경우(visible=false)는 무시.
    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        if (visible && intent.hasCategory(Intent.CATEGORY_HOME)) setLight(!lightOn);
    }

    // shortcut: 창 밝기로 조명을 켜고 끈다. 크레마 조명이 따라오지 않으면 제조사 방식으로 바꿔야 함
    void setLight(boolean on) {
        lightOn = on;
        WindowManager.LayoutParams lp = getWindow().getAttributes();
        lp.screenBrightness = on ? WindowManager.LayoutParams.BRIGHTNESS_OVERRIDE_FULL
                : WindowManager.LayoutParams.BRIGHTNESS_OVERRIDE_OFF;
        getWindow().setAttributes(lp);
        handler.removeCallbacks(lightOff);
        if (on) handler.postDelayed(lightOff, LIGHT_MS);
        if (status != null) status.setText(on ? "조명 켬 (1분 뒤 꺼짐)" : "조명 끔");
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

    /** -1: 끊김, 0~4: 신호 세기 (ACCESS_WIFI_STATE 권한만 필요) */
    int wifiLevel() {
        WifiManager wm = (WifiManager) getApplicationContext().getSystemService(WIFI_SERVICE);
        if (wm == null || !wm.isWifiEnabled()) return -1;
        WifiInfo info = wm.getConnectionInfo();
        if (info == null || info.getNetworkId() == -1 || info.getIpAddress() == 0) return -1;
        return WifiManager.calculateSignalLevel(info.getRssi(), WIFI_WORD.length);
    }

    int currentCode() {
        try { return getPackageManager().getPackageInfo(getPackageName(), 0).versionCode; }
        catch (Exception e) { return 0; }
    }

    String apkUrl() {
        String u = prefs.getString("url", DEFAULT_URL);
        return u.substring(0, u.lastIndexOf('/') + 1) + "crema-up.apk";
    }

    File apkFile() {
        File dir = Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DOWNLOADS);
        dir.mkdirs();
        return new File(dir, "crema-up.apk");
    }

    /** 서버 APK를 Download 폴더에 받고 그 versionCode를 돌려준다. 없거나 실패하면 -1. */
    int downloadApk() {
        HttpURLConnection c = null;
        File f = apkFile(), tmp = new File(f.getPath() + ".part");
        try {
            c = (HttpURLConnection) new URL(apkUrl() + "?t=" + System.currentTimeMillis()).openConnection();
            c.setConnectTimeout(15000);
            c.setReadTimeout(30000);
            c.setUseCaches(false);
            if (c.getResponseCode() != 200) return -1;
            InputStream in = c.getInputStream();
            OutputStream out = new FileOutputStream(tmp);
            try {
                byte[] buf = new byte[16384];
                for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
            } finally { in.close(); out.close(); }
            PackageInfo info = getPackageManager().getPackageArchiveInfo(tmp.getPath(), 0);
            if (info == null || !getPackageName().equals(info.packageName)) return -1; // 깨졌거나 다른 앱
            if (!tmp.renameTo(f)) return -1;
            return info.versionCode;
        } catch (Exception e) {
            return -1;
        } finally {
            if (c != null) c.disconnect();
            tmp.delete();
        }
    }

    void installUpdate() {
        Toast.makeText(this, "업데이트 확인 중…", Toast.LENGTH_SHORT).show();
        new Thread(new Runnable() {
            public void run() {
                final int code = downloadApk();
                runOnUiThread(new Runnable() {
                    public void run() {
                        if (code > 0) updateCode = code;
                        if (code <= currentCode()) {
                            Toast.makeText(MainActivity.this, code < 0 ? "서버에 APK가 없어요" : "최신 버전이에요", Toast.LENGTH_LONG).show();
                            return;
                        }
                        try {
                            startActivity(new Intent(Intent.ACTION_VIEW)
                                    .setDataAndType(Uri.fromFile(apkFile()), "application/vnd.android.package-archive")
                                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
                        } catch (Exception e) {
                            Toast.makeText(MainActivity.this, "설치 화면을 못 열었어요. 크레마 '앱 설치'에서 Download의 crema-up.apk를 고르세요", Toast.LENGTH_LONG).show();
                        }
                    }
                });
            }
        }).start();
    }

    // 맨 아래 작은 글씨: "● ○ ○   배터리 85% 충전 중 · 와이파이 좋음 · 갱신 12:50"
    void showStatus() {
        StringBuilder s = new StringBuilder(dots()).append("   ");
        int head = s.length();
        if (battery >= 0) s.append("배터리 ").append(battery).append('%').append(charging ? " 충전 중" : "");
        if (wifi != -2) s.append(s.length() > head ? " · " : "").append(wifi < 0 ? "와이파이 끊김" : "와이파이 " + WIFI_WORD[wifi]);
        if (fetchMsg.length() > 0) s.append(s.length() > head ? " · " : "").append(fetchMsg);
        if (updateCode > currentCode()) s.append(" · 업데이트 있음 (길게 눌러 설치)");
        status.setText(s.toString());
    }

    /** 페이지 점: 지금 페이지는 ●, 나머지는 ○ */
    String dots() {
        StringBuilder d = new StringBuilder();
        for (int i = 0; i < PAGE_SUFFIX.length; i++) d.append(i == 0 ? "" : " ").append(i == page ? '●' : '○');
        return d.toString();
    }

    /** d = 1: 다음 페이지, d = -1: 이전 페이지 (끝에서는 처음으로 돌아감) */
    void step(int d) {
        showPage((page + d + PAGE_SUFFIX.length) % PAGE_SUFFIX.length);
    }

    void showPage(int p) {
        page = p;
        int clockShown = p == 0 ? View.VISIBLE : View.GONE;
        clock.setVisibility(clockShown);
        date.setVisibility(clockShown);
        image.setImageBitmap(pics[p]);
        handler.removeCallbacks(backHome);
        if (p != 0) handler.postDelayed(backHome, BACK_HOME_MS);
        if (p != 0 && pics[p] == null) status.setText(dots() + "   이 화면은 아직 준비 중이에요");
        else showStatus();
    }

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        switch (keyCode) {
            case KeyEvent.KEYCODE_PAGE_UP: case KeyEvent.KEYCODE_DPAD_LEFT: case KeyEvent.KEYCODE_DPAD_UP:
                step(-1); return true;
            case KeyEvent.KEYCODE_PAGE_DOWN: case KeyEvent.KEYCODE_DPAD_RIGHT: case KeyEvent.KEYCODE_DPAD_DOWN:
                step(1); return true;
            default:
                // 크레마 옆 버튼이 어떤 코드로 오는지 모르므로 화면에 띄워 확인
                status.setText("키 코드 " + keyCode + " (" + KeyEvent.keyCodeToString(keyCode) + ")");
                return super.onKeyDown(keyCode, event);
        }
    }

    void download(String url) {
        final Bitmap[] got = new Bitmap[PAGE_SUFFIX.length];
        String error = null;
        for (int i = 0; i < PAGE_SUFFIX.length; i++) {
            try {
                got[i] = fetchBitmap(url.replace(".png", PAGE_SUFFIX[i] + ".png"));
            } catch (Exception e) {
                if (i == 0) error = e.getClass().getSimpleName() + ": " + e.getMessage(); // 상태줄은 메인 그림 기준
            }
        }
        final String err = error;
        final int code = downloadApk(); // 30분마다 새 버전이 있는지 확인 (APK가 작아서 통째로 받아 비교)
        runOnUiThread(new Runnable() {
            public void run() {
                loading = false;
                updateCode = code;
                String now = timeFmt.format(new Date());
                for (int i = 0; i < got.length; i++) if (got[i] != null) pics[i] = got[i]; // 실패하면 이전 그림 유지
                fetchMsg = err == null ? "갱신 " + now : "실패 " + now + " · " + err;
                showPage(page);
                handler.removeCallbacks(fetch);
                handler.postDelayed(fetch, err == null ? OK_INTERVAL_MS : RETRY_MS);
            }
        });
    }

    Bitmap fetchBitmap(String url) throws IOException {
        Bitmap bmp;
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
            return bmp;
        } finally {
            if (c != null) c.disconnect();
        }
    }

    // 홈 화면으로 쓰면 뒤로가기로 나갈 곳이 없으므로 무시. 나가기는 길게 눌러 메뉴에서.
    @Override
    public void onBackPressed() { }

    void showMenu() {
        new AlertDialog.Builder(this)
                .setItems(new String[]{"이미지 주소 바꾸기", "설정 열기", "홈 화면 다시 고르기 (크레마 기본 홈으로)", "앱 업데이트"},
                        new DialogInterface.OnClickListener() {
                            public void onClick(DialogInterface d, int which) {
                                if (which == 0) editUrl();
                                else if (which == 1) startActivity(new Intent(Settings.ACTION_SETTINGS));
                                else if (which == 3) installUpdate();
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
