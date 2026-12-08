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
import java.io.FileWriter;
import java.io.OutputStream;
import android.graphics.Bitmap;
import android.graphics.BitmapFactory;
import android.graphics.Color;
import android.graphics.Paint;
import android.graphics.Typeface;
import android.net.wifi.WifiInfo;
import android.net.wifi.WifiManager;
import android.os.Bundle;
import android.os.Handler;
import android.text.TextUtils;
import android.util.TypedValue;
import android.view.Gravity;
import android.view.KeyEvent;
import android.view.MotionEvent;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.TextView;

import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/**
 * 홈서버가 만든 PNG(758×1024, 30분마다)를 화면에 꽉 채우고, 그 위에 글자를 얹는다:
 * 메인 왼쪽 위 시계·날짜(1분마다 글자만 갱신), 모든 페이지 맨 아래 바닥 줄 아래의 페이지 점·배터리·이전/다음 페이지 이름.
 * 서버(appdaemon/crema.py)는 그 자리를 비워 둔다. 위치는 그림 좌표(IMG_*)로 정하고 화면 크기에 맞춰 늘린다.
 */
public class MainActivity extends Activity {
    static final String DEFAULT_URL = "http://192.168.50.243/local/crema.png";
    static final long OK_INTERVAL_MS = 30 * 60 * 1000L;
    static final long RETRY_MS = 5 * 60 * 1000L; // 실패하면 5분 뒤 (와이파이를 1분마다 켜고 끄지 않게)
    // 배터리 아끼기 (2026-12-08 사용자 요청): 와이파이는 평소 꺼 두고, 받을 때만 켰다가 끈다.
    // 밤 QUIET_FROM시~QUIET_TO시는 받지 않는다. 5초 눌러 메뉴를 열면 TEMP_WIFI_MS 동안 켜 둔다(수신 서버·지그비 버튼도 그때만).
    static final int QUIET_FROM = 22, QUIET_TO = 7;
    static final long TEMP_WIFI_MS = 10 * 60 * 1000L;
    volatile long wifiUntil; // 이 시각까지는 와이파이를 끄지 않는다
    long lastFetch; // 마지막으로 잘 받은 시각
    // 밤에는 기기를 재운다 (2026-12-08 사용자 요청): 22시에 홈 화면을 크레마 절전 화면 그림(내부 저장소 sleep 폴더)으로
    // 저장하고 '화면 켜 두기'를 푼다 → 크레마 스크린세이버 시간(설정 5분) 뒤 잠들며 그 그림을 띄운다. 7시에 알람으로 깨운다.
    // 밤에 전원 버튼으로 깨우면 시계가 다시 돌고, 스크린세이버 시간이 지나면 또 잔다.
    // Handler 시간은 잠든 동안 멈추므로 22시 예약은 깨어날 때(onResume)마다 다시 건다.
    static final String MORNING = "com.hee.cremaup.MORNING";
    final Runnable goodnight = new Runnable() {
        public void run() {
            if (!quiet()) return;
            backHome.run();
            clock.setText("쉬는 중");
            handler.postDelayed(new Runnable() {
                public void run() { saveSleepImage(); nightMode(); }
            }, 3000); // 전자잉크에 그려진 뒤 저장
        }
    };
    final Runnable wifiOff = new Runnable() {
        public void run() {
            long left = wifiUntil - System.currentTimeMillis();
            if (left > 0 || loading) { handler.removeCallbacks(this); handler.postDelayed(this, Math.max(left, 0) + 5000); return; }
            WifiManager wm = (WifiManager) getApplicationContext().getSystemService(WIFI_SERVICE);
            if (wm != null) wm.setWifiEnabled(false);
            showStatus();
        }
    };

    // 그림 좌표 (crema.py의 W, H, FOOT, CLOCK_W와 같아야 한다)
    static final int IMG_W = 758, IMG_H = 1024, FOOT = IMG_H - 62, CLOCK_W = 372;
    static final int CLOCK_BASE = 118, CLOCK_SIZE = 116, DATE_BASE = 174, DATE_SIZE = 34, FOOT_SIZE = 24;
    // 사진 페이지: 사진이 화면 전체이고 바닥 줄은 숨긴다. 서버가 흰색으로 바래게 한 오른쪽 아래 구석에 시계를 쓴다
    // (오른쪽 끝 x = IMG_W - 24, 글자 바닥 y = IMG_H - PHOTO_CLOCK_BOTTOM). 배터리가 적으면 시계 앞에 붙인다.
    static final int PHOTO_CLOCK_SIZE = 60, PHOTO_CLOCK_BOTTOM = 22, LOW_BATTERY = 20;
    // 바닥 줄 글씨(이전/다음 페이지·배터리). 전자잉크에서 연한 회색은 묻혀서 #333으로.
    static final int DARK = Color.rgb(51, 51, 51);

    final Handler handler = new Handler();
    final SimpleDateFormat timeFmt = new SimpleDateFormat("h:mm", Locale.KOREA); // 12시간제(2026-12-05 사용자 요청), 오전/오후 표시는 없음
    final SimpleDateFormat ampmFmt = new SimpleDateFormat("a", Locale.KOREA); // "오전"/"오후"
    static final float AMPM_SCALE = 0.4f; // 메인 시계 앞 "오후" 글씨 크기(시각 대비)
    final SimpleDateFormat dateFmt = new SimpleDateFormat("M월 d일 (E)", Locale.KOREA);
    TextView clock, date, left, dots, right, photoClock;
    View flash;
    Bitmap shownPhoto; // 사진 페이지에 지금 떠 있는 그림(바뀌면 잔상을 지운다). 다른 페이지로 가면 null
    static final long FLASH_MS = 500; // 전자잉크가 한 번 전체를 그리는 데 걸리는 시간쯤

    final Runnable flashWhite = new Runnable() {
        public void run() { flash.setBackgroundColor(Color.WHITE); handler.postDelayed(flashOff, FLASH_MS); }
    };
    final Runnable flashOff = new Runnable() {
        public void run() { flash.setVisibility(View.GONE); }
    };
    String fetchMsg = "";
    boolean fetchFailed;
    int battery = -1;
    boolean charging;
    int wifi = -2; // -2 모름, -1 끊김, 0~4 신호 세기
    ImageView image;
    SharedPreferences prefs;
    WifiManager.WifiLock wifiLock;
    boolean loading; // UI 스레드에서만 읽고 씀
    // 0 홈(시계 + 날씨 + 학교·유치원 한 줄씩), 1 알림장: 학교 알림장(하이클래스) + 유치원 알림(키즈노트+소식지),
    // 2 오늘·내일 식단, 3 학교(급식·학사일정, 나이스), 4 달력·5 포스트잇(언제쉬어, 이번 달 ±2개월, 포스트잇은 4개씩 여러 장).
    // 서버 파일: crema.png, crema_kidsnote.png, crema_menu.png, crema_school.png, crema_cal.png, crema_memo.png, crema_photo.png(사진 액자).
    // 다른 달은 crema_cal_m1.png·_p2 처럼 꼬리가 붙고, 포스트잇 2장째부터는 crema_memo_p1_2.png 처럼 _장 번호가 붙는다.
    // 받은 적 없는 그림의 페이지는 건너뛴다.
    // 오른쪽 버튼·왼쪽으로 밀기는 다음 페이지, 왼쪽 버튼·오른쪽으로 밀기는 이전 페이지, 바닥 점 탭은 그 페이지. 1분 지나면 홈으로.
    static final String[] PAGE_SUFFIX = {"", "_kidsnote", "_menu", "_school", "_cal", "_memo", "_photo"};
    static final String[] PAGE_NAME = {"홈", "알림장", "유치원 식단", "학교", "달력", "포스트잇", "사진"};
    static final String[] PAGE_KEY = {"home", "kidsnote", "menu", "school", "cal", "memo", "photo"}; // 수신 서버 /page/이름
    static final int CAL_PAGE = 4, MEMO_PAGE = 5, MAX_MONTH = 2; // 서버가 이번 달 ±2개월만 그린다
    int monthOff = 0, memoPage = 1; // 달력·포스트잇에서 보고 있는 달(이번 달 기준)과 포스트잇 장
    static final int PORT = 8080; // HA(rest_command)·지그비 버튼이 부르는 수신 서버. 집 안 와이파이에서만 쓴다.
    java.net.ServerSocket server;
    static final long BACK_HOME_MS = 60 * 1000L;
    static final long CAL_HOME_MS = 3 * 60 * 1000L; // 달력은 오래 보니 3분 뒤에 메인으로 (2026-12-05 사용자 요청)
    static final int PHOTO_PAGE = 6; // PAGE_SUFFIX의 "_photo"
    // 사진: 서버가 30분마다 다음 사진 PHOTO_COUNT장(crema_photo.png, _photo_2 …)을 그려 둔다. 탭·오른쪽 버튼으로 다음 장.
    // 사진 페이지에 있으면 PHOTO_STEP_MS마다 저절로 다음 장 (6장 × 5분 = 서버가 새로 그리는 30분, 2026-12-05 사용자 요청)
    static final int PHOTO_COUNT = 6;
    static final long PHOTO_STEP_MS = 5 * 60 * 1000L;
    int photoIdx = 1;
    final Runnable photoStep = new Runnable() {
        public void run() { if (page == PHOTO_PAGE) nextPhoto(1); }
    };
    final Bitmap[] pics = new Bitmap[PAGE_SUFFIX.length];
    int page = 0;
    float touchX, touchY;
    boolean swiped;
    static final float SWIPE_PX = 100; // 600px 너비 화면 기준, 이만큼 넘게 옆으로 밀면 페이지 넘기기
    static final int HEAD_H = 100, MONTH_X0 = 480, MONTH_MID = 655; // 달력 제목 줄의 ◀ ▶ 누르는 자리(그림 좌표)
    // 메뉴(앱 업데이트·홈 지정 풀기 등)는 5초 눌러야 열린다: 실수로 열리지 않게 (2026-12-05 사용자 요청)
    static final long MENU_HOLD_MS = 5000;
    boolean menuShown;
    final Runnable menuHold = new Runnable() {
        public void run() {
            menuShown = true;
            wifiUntil = System.currentTimeMillis() + TEMP_WIFI_MS; // 와이파이 잠깐 켜기 + 바로 새로 받기
            handler.removeCallbacks(fetch);
            handler.post(fetch);
            showMenu();
        }
    };
    static final long LIGHT_MS = 60 * 1000L;
    // 크레마 프런트라이트는 창 밝기(screenBrightness)를 따라오지 않는다. sysfs 백라이트(권한 666, 0~160)에 직접 쓴다.
    static final String BACKLIGHT = "/sys/class/backlight/pwm-backlight.0/brightness";
    static final int LIGHT_LEVEL = 100;
    boolean lightOn, visible;
    int updateCode = -1; // 서버 APK의 versionCode

    final Runnable lightOff = new Runnable() {
        public void run() { setLight(false); }
    };

    final Runnable backHome = new Runnable() {
        public void run() {
            showPage(0);
            if (monthOff != 0 || memoPage != 1) { monthOff = 0; memoPage = 1; handler.removeCallbacks(fetch); handler.post(fetch); }
        }
    };

    final Runnable tick = new Runnable() {
        public void run() {
            Date now = new Date();
            clock.setText(mainClockText(now));
            date.setText(dateFmt.format(now));
            photoClock.setText(photoClockText(now));
            // 배터리·와이파이는 따로 리시버를 두지 않고 1분마다 현재 값만 읽는다
            Intent b = registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
            int pct = b == null ? -1 : b.getIntExtra(BatteryManager.EXTRA_LEVEL, 0) * 100 / Math.max(1, b.getIntExtra(BatteryManager.EXTRA_SCALE, 100));
            boolean chg = b != null && b.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) != 0;
            int w = wifiLevel();
            if (pct != battery || chg != charging || w != wifi || wifiUntil > now.getTime()) { battery = pct; charging = chg; wifi = w; showStatus(); }
            handler.postDelayed(this, 60000 - System.currentTimeMillis() % 60000);
        }
    };

    boolean quiet() {
        int h = java.util.Calendar.getInstance().get(java.util.Calendar.HOUR_OF_DAY);
        return h >= QUIET_FROM || h < QUIET_TO;
    }

    /** 밤: 화면 켜 두기를 풀고 7시 알람을 건다 (BootReceiver가 받아 화면을 켜고 이 화면을 띄운다). */
    void nightMode() {
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        java.util.Calendar at = java.util.Calendar.getInstance();
        if (at.get(java.util.Calendar.HOUR_OF_DAY) >= QUIET_TO) at.add(java.util.Calendar.DATE, 1);
        at.set(java.util.Calendar.HOUR_OF_DAY, QUIET_TO);
        at.set(java.util.Calendar.MINUTE, 0);
        at.set(java.util.Calendar.SECOND, 0);
        android.app.PendingIntent pi = android.app.PendingIntent.getBroadcast(this, 0,
                new Intent(this, BootReceiver.class).setAction(MORNING), android.app.PendingIntent.FLAG_UPDATE_CURRENT);
        ((android.app.AlarmManager) getSystemService(ALARM_SERVICE)).setExact(android.app.AlarmManager.RTC_WAKEUP, at.getTimeInMillis(), pi);
    }

    /** 지금 화면을 크레마 절전 화면 그림으로 (내부 저장소/sleep, 758×1024 PNG). */
    void saveSleepImage() {
        View v = getWindow().getDecorView();
        if (v.getWidth() == 0) return;
        Bitmap b = Bitmap.createBitmap(v.getWidth(), v.getHeight(), Bitmap.Config.ARGB_8888);
        v.draw(new android.graphics.Canvas(b));
        Bitmap s = Bitmap.createScaledBitmap(b, 758, 1024, true);
        File dir = new File(Environment.getExternalStorageDirectory(), "sleep");
        dir.mkdirs();
        try {
            OutputStream out = new FileOutputStream(new File(dir, "crema-dashboard.png"));
            try { s.compress(Bitmap.CompressFormat.PNG, 100, out); } finally { out.close(); }
        } catch (IOException e) {
            logKey("절전 그림 저장 실패: " + e.getMessage());
        }
    }

    final Runnable fetch = new Runnable() {
        public void run() {
            if (loading) return;
            java.util.Calendar c = java.util.Calendar.getInstance();
            int h = c.get(java.util.Calendar.HOUR_OF_DAY);
            if ((h >= QUIET_FROM || h < QUIET_TO) && wifiUntil < c.getTimeInMillis()) { // 밤: 아침 7시에 받는다
                java.util.Calendar at = (java.util.Calendar) c.clone();
                if (h >= QUIET_FROM) at.add(java.util.Calendar.DATE, 1);
                at.set(java.util.Calendar.HOUR_OF_DAY, QUIET_TO);
                at.set(java.util.Calendar.MINUTE, 0);
                at.set(java.util.Calendar.SECOND, 0);
                handler.removeCallbacks(this);
                handler.postDelayed(this, at.getTimeInMillis() - c.getTimeInMillis());
                handler.post(wifiOff);
                return;
            }
            loading = true;
            final String url = prefs.getString("url", DEFAULT_URL);
            new Thread(new Runnable() {
                public void run() { waitWifi(0); download(url); }
            }).start();
        }
    };

    @Override
    protected void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        prefs = getPreferences(MODE_PRIVATE);

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.WHITE);
        image = new ImageView(this);
        image.setScaleType(ImageView.ScaleType.FIT_CENTER);
        root.addView(image, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        clock = overlay(root, true, Color.BLACK);
        date = overlay(root, true, Color.BLACK);
        left = overlay(root, false, DARK);
        dots = overlay(root, false, Color.BLACK);
        right = overlay(root, false, DARK);
        dots.setGravity(Gravity.CENTER_HORIZONTAL);
        right.setGravity(Gravity.RIGHT);
        photoClock = overlay(root, true, Color.BLACK);
        photoClock.setVisibility(View.GONE);
        // 잔상 지우기용 화면 전체 덮개(맨 위). 사진 페이지에 들어가거나 사진이 바뀔 때 검게 → 희게 깜빡인다.
        flash = new View(this);
        flash.setVisibility(View.GONE);
        root.addView(flash, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        root.addOnLayoutChangeListener(new View.OnLayoutChangeListener() {
            public void onLayoutChange(View v, int l, int t, int r, int b, int ol, int ot, int or, int ob) {
                if (r - l != or - ol || b - t != ob - ot) placeOverlay(r - l, b - t);
            }
        });
        // 화면 탭은 아무 데나 넘기지 않는다(실수 방지). 넘기기: 물리 버튼, 좌우로 밀기, 바닥 줄(점 = 그 페이지, ◀ 이전 · ▶ 다음).
        // 달력: 날짜 칸 = 그날 내용, 제목 오른쪽 ◀ ▶ = 지난달·다음 달 (2026-12-05 사용자 요청)
        image.setOnTouchListener(new View.OnTouchListener() {
            public boolean onTouch(View v, MotionEvent e) {
                switch (e.getAction()) {
                    case MotionEvent.ACTION_DOWN:
                        touchX = e.getX(); touchY = e.getY(); menuShown = false; swiped = false;
                        handler.postDelayed(menuHold, MENU_HOLD_MS);
                        break;
                    case MotionEvent.ACTION_MOVE:
                        if (Math.abs(e.getX() - touchX) > 40 || Math.abs(e.getY() - touchY) > 40) handler.removeCallbacks(menuHold);
                        break;
                    case MotionEvent.ACTION_UP:
                        handler.removeCallbacks(menuHold);
                        float dx = e.getX() - touchX, dy = e.getY() - touchY;
                        if (!menuShown && Math.abs(dx) > SWIPE_PX * v.getWidth() / 600f && Math.abs(dx) > 1.5f * Math.abs(dy)) {
                            swiped = true; // 손 뗌이 탭(onClick)으로도 먹지 않게
                            step(dx < 0 ? 1 : -1);
                        }
                        break;
                    case MotionEvent.ACTION_CANCEL:
                        handler.removeCallbacks(menuHold);
                        break;
                }
                return false;
            }
        });
        image.setOnClickListener(new View.OnClickListener() {
            public void onClick(View v) {
                if (menuShown || swiped) return; // 메뉴를 띄운 손 뗌·밀기는 탭이 아님
                // 화면 좌표 → 그림 좌표 (FIT_CENTER, placeOverlay와 같은 계산)
                float sc = Math.min(v.getWidth() / (float) IMG_W, v.getHeight() / (float) IMG_H);
                float ix = (touchX - (v.getWidth() - IMG_W * sc) / 2) / sc, iy = (touchY - (v.getHeight() - IMG_H * sc) / 2) / sc;
                if (page == PHOTO_PAGE) { nextPhoto(ix < IMG_W / 2f ? -1 : 1); return; } // 사진: 왼쪽 탭 = 이전 사진, 오른쪽 탭 = 다음 사진
                if (iy > FOOT) { footerTap(ix, sc); return; }
                if (page != CAL_PAGE) return;
                if (iy < HEAD_H && ix >= MONTH_X0) { // 제목 오른쪽 ◀ ▶ (crema.py render_calendar와 같은 자리)
                    openSub(CAL_PAGE, ix < MONTH_MID ? Math.max(-MAX_MONTH, monthOff - 1) : Math.min(MAX_MONTH, monthOff + 1), 1);
                    return;
                }
                showDay(ix, iy);
            }
        });
        setContentView(root);

        wifiLock = ((WifiManager) getApplicationContext().getSystemService(WIFI_SERVICE))
                .createWifiLock(WifiManager.WIFI_MODE_FULL, "crema-up");
        wifiLock.acquire();
        setLight(false);
        handler.post(tick);
        handler.post(fetch);
        startServer();
    }

    TextView overlay(FrameLayout root, boolean bold, int color) {
        TextView t = new TextView(this);
        t.setTextColor(color);
        t.setIncludeFontPadding(false);
        t.setSingleLine(true);
        t.setEllipsize(TextUtils.TruncateAt.END);
        if (bold) t.setTypeface(Typeface.DEFAULT_BOLD);
        // 글자를 눌러도 그림의 탭·길게 누르기가 그대로 먹게
        t.setClickable(false);
        t.setFocusable(false);
        root.addView(t, new FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT));
        return t;
    }

    /** 그림(FIT_CENTER)이 화면에 놓인 자리에 맞춰 글자 크기와 위치를 정한다. */
    void placeOverlay(int vw, int vh) {
        float s = Math.min(vw / (float) IMG_W, vh / (float) IMG_H);
        float ox = (vw - IMG_W * s) / 2, oy = (vh - IMG_H * s) / 2;
        // 시계: 시계 자리(x 24 ~ CLOCK_W-24)에 들어가도록 글씨 크기를 맞춘다
        float size = CLOCK_SIZE * s;
        Paint p = new Paint(clock.getPaint());
        p.setTextSize(size);
        float room = (CLOCK_W - 48) * s;
        float need = p.measureText("00:00") + AMPM_SCALE * p.measureText("오후 ");
        if (need > room) size *= room / need;
        put(clock, size, ox + 24 * s, oy + CLOCK_BASE * s, ViewGroup.LayoutParams.WRAP_CONTENT, true);
        put(date, DATE_SIZE * s, ox + 26 * s, oy + DATE_BASE * s, ViewGroup.LayoutParams.WRAP_CONTENT, true);
        // 바닥 줄 아래 한 줄(가운데 높이 FOOT + 31): 왼쪽 이전 페이지, 가운데 점, 오른쪽 다음 페이지·배터리·갱신 시각
        float mid = oy + (FOOT + 31) * s, half = (IMG_W / 2f - 70) * s;
        put(left, FOOT_SIZE * s, ox + 24 * s, mid, (int) half, false);
        put(dots, FOOT_SIZE * s, ox, mid, (int) (IMG_W * s), false);
        put(right, FOOT_SIZE * s, ox + (IMG_W - 24) * s - half, mid, (int) half, false);
        // 사진 시계: 바랜 오른쪽 아래 구석. 오른쪽 끝에 맞추고 글자 바닥선을 IMG_H - PHOTO_CLOCK_BOTTOM에 둔다
        photoClock.setTextSize(TypedValue.COMPLEX_UNIT_PX, PHOTO_CLOCK_SIZE * s);
        FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.gravity = Gravity.RIGHT | Gravity.BOTTOM;
        lp.rightMargin = Math.round(vw - (ox + (IMG_W - 24) * s));
        lp.bottomMargin = Math.round(vh - (oy + (IMG_H - PHOTO_CLOCK_BOTTOM) * s) - photoClock.getPaint().getFontMetrics().descent);
        photoClock.setLayoutParams(lp);
    }

    /** baseline이면 y가 글자 바닥선, 아니면 글자 가운데 높이. */
    void put(TextView t, float px, float x, float y, int width, boolean baseline) {
        t.setTextSize(TypedValue.COMPLEX_UNIT_PX, px);
        Paint.FontMetrics fm = t.getPaint().getFontMetrics();
        float top = baseline ? y + fm.ascent : y - (fm.descent - fm.ascent) / 2;
        FrameLayout.LayoutParams lp = new FrameLayout.LayoutParams(width, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.leftMargin = Math.round(x);
        lp.topMargin = Math.round(top);
        t.setLayoutParams(lp);
    }

    // 크레마는 왼쪽 버튼을 길게 누르면 시스템이 화면 새로고침을 하며 "refresh_screen" 방송을 보낸다(PC에서 확인, 2026-12-05).
    // 앱이 떠 있는 동안만 들어서 메인으로 간다. 새로고침 자체는 시스템이 그대로 한다.
    final android.content.BroadcastReceiver refreshReceiver = new android.content.BroadcastReceiver() {
        public void onReceive(android.content.Context c, Intent i) {
            logKey("REFRESH_SCREEN → 메인");
            backHome.run();
        }
    };

    @Override
    protected void onResume() {
        super.onResume();
        visible = true;
        registerReceiver(refreshReceiver, new IntentFilter("refresh_screen"));
        handler.removeCallbacks(tick); // 잠들었다 깨면 밀린 시계부터
        handler.post(tick);
        if (quiet()) { nightMode(); return; }
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        java.util.Calendar at = java.util.Calendar.getInstance();
        at.set(java.util.Calendar.HOUR_OF_DAY, QUIET_FROM);
        at.set(java.util.Calendar.MINUTE, 0);
        at.set(java.util.Calendar.SECOND, 5); // 22:00 시계 갱신 뒤에
        handler.removeCallbacks(goodnight);
        handler.postDelayed(goodnight, at.getTimeInMillis() - System.currentTimeMillis());
        if (System.currentTimeMillis() - lastFetch > OK_INTERVAL_MS) { handler.removeCallbacks(fetch); handler.post(fetch); }
    }

    @Override
    protected void onPause() {
        unregisterReceiver(refreshReceiver);
        super.onPause();
    }

    @Override
    protected void onStop() { visible = false; super.onStop(); }

    // 홈 화면으로 지정돼 있으면 홈 버튼마다 여기로 온다. 다른 앱에서 돌아온 경우(visible=false)는 무시.
    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        if (visible && intent.hasCategory(Intent.CATEGORY_HOME)) setLight(!lightOn);
    }

    void setLight(boolean on) {
        lightOn = on;
        String err = writeSys(BACKLIGHT, on ? LIGHT_LEVEL : 0);
        handler.removeCallbacks(lightOff);
        if (on) handler.postDelayed(lightOff, LIGHT_MS);
        if (right != null) right.setText(err != null ? "조명 실패: " + err : on ? "조명 켬 (1분 뒤 꺼짐)" : "조명 끔");
    }

    static String writeSys(String path, int value) {
        FileWriter w = null;
        try {
            w = new FileWriter(path);
            w.write(String.valueOf(value));
            return null;
        } catch (IOException e) {
            return e.getMessage();
        } finally {
            if (w != null) try { w.close(); } catch (IOException ignored) { }
        }
    }

    @Override
    protected void onDestroy() {
        handler.removeCallbacksAndMessages(null);
        if (wifiLock.isHeld()) wifiLock.release();
        try { if (server != null) server.close(); } catch (IOException ignored) { }
        super.onDestroy();
    }

    /** 작업 스레드에서: 와이파이를 켜고 붙을 때까지 최대 60초 기다린다. keepMs 동안은 끄지 않고, 그 뒤 wifiOff가 끈다. */
    boolean waitWifi(long keepMs) {
        wifiUntil = Math.max(wifiUntil, System.currentTimeMillis() + keepMs);
        handler.removeCallbacks(wifiOff);
        handler.postDelayed(wifiOff, 90 * 1000L); // 받는 중이면(loading) wifiOff가 알아서 미룬다
        WifiManager wm = (WifiManager) getApplicationContext().getSystemService(WIFI_SERVICE);
        if (wm != null && !wm.isWifiEnabled()) wm.setWifiEnabled(true);
        for (int i = 0; i < 60 && wifiLevel() < 0; i++) {
            try { Thread.sleep(1000); } catch (InterruptedException e) { return false; }
        }
        return wifiLevel() >= 0;
    }

    /** -1: 끊김, 0~4: 신호 세기 (ACCESS_WIFI_STATE 권한만 필요) */
    int wifiLevel() {
        WifiManager wm = (WifiManager) getApplicationContext().getSystemService(WIFI_SERVICE);
        if (wm == null || !wm.isWifiEnabled()) return -1;
        WifiInfo info = wm.getConnectionInfo();
        if (info == null || info.getNetworkId() == -1 || info.getIpAddress() == 0) return -1;
        return WifiManager.calculateSignalLevel(info.getRssi(), 5);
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

    /** 받은 그림이 있는 페이지만 보인다(홈은 늘). */
    boolean available(int p) { return p == 0 || pics[p] != null; }

    /** d = 1: 다음, d = -1: 이전 보이는 페이지 (끝에서는 처음으로). */
    int neighbor(int d) {
        int n = PAGE_SUFFIX.length, p = page;
        for (int i = 0; i < n; i++) {
            p = (p + d + n) % n;
            if (available(p)) return p;
        }
        return page;
    }

    // 바닥 줄 아래: 왼쪽 "◀ 홈", 가운데 "○ ● ○", 오른쪽 "식단 ▶ · 85%" (홈에서는 "85% · 12:50")
    void showStatus() {
        StringBuilder d = new StringBuilder();
        for (int i = 0; i < PAGE_SUFFIX.length; i++) {
            if (!available(i)) continue;
            d.append(d.length() == 0 ? "" : "  ").append(i == page ? '●' : '○');
        }
        dots.setText(d.toString());
        left.setText(page == 0 ? "" : "◀ " + PAGE_NAME[neighbor(-1)]);
        StringBuilder r = new StringBuilder();
        if (updateCode > currentCode()) r.append("업데이트 있음 (5초 눌러 설치) · ");
        long on = wifiUntil - System.currentTimeMillis();
        if (on > 0) r.append("와이파이 켬 ").append(on / 60000 + 1).append("분 · ");
        if (page != 0) r.append(PAGE_NAME[neighbor(1)]).append(" ▶ · ");
        if (battery >= 0) r.append(charging ? "충전 " : "").append(battery).append('%'); // '유치원 식단 ▶'과 한 줄에 들게 짧게
        if (page == 0 || fetchFailed) r.append(r.length() > 0 ? " · " : "").append(fetchMsg);
        right.setText(r.toString());
    }

    /** 메인 시계: 작게 "오후 " + 크게 "3:05" (2026-12-05 사용자 요청, 사진 페이지 시계는 "3:05"만). */
    CharSequence mainClockText(Date now) {
        String pre = ampmFmt.format(now) + " ";
        android.text.SpannableString s = new android.text.SpannableString(pre + timeFmt.format(now));
        s.setSpan(new android.text.style.RelativeSizeSpan(AMPM_SCALE), 0, pre.length(), 0);
        return s;
    }

    /** 사진 페이지 구석 글씨: "11:50", 배터리가 적고 충전 중이 아니면 앞에 작게 "배터리 15%  ". */
    CharSequence photoClockText(Date now) {
        String t = timeFmt.format(now);
        if (battery < 0 || battery > LOW_BATTERY || charging) return t;
        String pre = "배터리 " + battery + "%  ";
        android.text.SpannableString s = new android.text.SpannableString(pre + t);
        s.setSpan(new android.text.style.RelativeSizeSpan(0.45f), 0, pre.length(), 0);
        return s;
    }

    /** 전자잉크 잔상 지우기: 덮개를 검게(FLASH_MS) → 희게(FLASH_MS) → 치워서 밑의 그림이 새로 그려지게 한다. */
    void deghost() {
        handler.removeCallbacks(flashWhite);
        handler.removeCallbacks(flashOff);
        flash.setBackgroundColor(Color.BLACK);
        flash.setVisibility(View.VISIBLE);
        handler.postDelayed(flashWhite, FLASH_MS);
    }

    void step(int d) {
        goPage(neighbor(d));
    }

    /** 페이지로 가기. 달력·포스트잇은 이번 달·1장부터 (수신 서버 /page/이름과 같다). */
    void goPage(int p) {
        if (p == CAL_PAGE || p == MEMO_PAGE) openSub(p, 0, 1);
        else if (available(p)) showPage(p);
    }

    /** 바닥 줄 탭(그림 x 좌표): 점이면 그 페이지, 점들 왼쪽이면 이전, 오른쪽이면 다음. sc = 그림→화면 배율. */
    void footerTap(float ix, float sc) {
        java.util.List<Integer> av = new java.util.ArrayList<Integer>();
        for (int i = 0; i < PAGE_SUFFIX.length; i++) if (available(i)) av.add(i);
        String t = dots.getText().toString(); // "●  ○  ○" (showStatus): 점 i는 글자 3*i
        Paint p = dots.getPaint();
        float tw = p.measureText(t) / sc, x0 = IMG_W / 2f - tw / 2;
        int best = -1;
        float bd = Float.MAX_VALUE;
        for (int i = 0; i < av.size() && 3 * i < t.length(); i++) {
            float cx = x0 + (p.measureText(t, 0, 3 * i) + p.measureText(t, 3 * i, 3 * i + 1) / 2) / sc;
            if (Math.abs(ix - cx) < bd) { bd = Math.abs(ix - cx); best = i; }
        }
        if (best >= 0 && bd < DOT_HIT) goPage(av.get(best));
        else if (ix < x0) { if (page != 0) step(-1); }
        else if (ix > x0 + tw) step(1);
    }
    static final float DOT_HIT = 28; // 점 가운데에서 이만큼(그림 px) 안이면 그 점

    void showPage(int p) {
        page = p;
        int clockShown = p == 0 ? View.VISIBLE : View.GONE;
        clock.setVisibility(clockShown);
        date.setVisibility(clockShown);
        // 사진 페이지는 액자처럼: 바닥 줄(이전/다음·점·배터리)을 숨기고 구석 시계만
        boolean photo = p == PHOTO_PAGE;
        photoClock.setText(photoClockText(new Date()));
        photoClock.setVisibility(photo ? View.VISIBLE : View.GONE);
        int foot = photo ? View.GONE : View.VISIBLE;
        left.setVisibility(foot);
        dots.setVisibility(foot);
        right.setVisibility(foot);
        image.setImageBitmap(pics[p]);
        // 사진은 회색이 많아 부분 갱신으로 바꾸면 앞 화면이 비친다. 들어올 때와 사진이 바뀔 때 화면 전체를 검게 → 희게 깜빡여 지운다.
        if (photo && pics[p] != shownPhoto) deghost();
        shownPhoto = photo ? pics[p] : null;
        handler.removeCallbacks(backHome);
        handler.removeCallbacks(photoStep); // 사진이 바뀔 때마다(저절로든 탭이든) 5분을 다시 잰다
        if (photo) handler.postDelayed(photoStep, PHOTO_STEP_MS);
        // 사진 페이지는 액자로 두는 곳이라 메인으로 돌아가지 않는다
        if (p != 0 && p != PHOTO_PAGE) handler.postDelayed(backHome, p == CAL_PAGE ? CAL_HOME_MS : BACK_HOME_MS);
        showStatus();
    }

    // ---------- 진단: 키·포커스 기록 (GET /keys 로 읽는다, 최근 40개) ----------
    final java.util.ArrayDeque<String> keyLog = new java.util.ArrayDeque<String>();

    void logKey(String s) {
        String line = new SimpleDateFormat("HH:mm:ss.SSS", Locale.KOREA).format(new Date()) + " " + s;
        synchronized (keyLog) {
            keyLog.addLast(line);
            while (keyLog.size() > 40) keyLog.removeFirst();
        }
    }

    String keyLogText() {
        StringBuilder b = new StringBuilder();
        synchronized (keyLog) { for (String s : keyLog) b.append(s).append('\n'); }
        return b.length() == 0 ? "(기록 없음)\n" : b.toString();
    }

    @Override
    public boolean dispatchKeyEvent(KeyEvent e) {
        logKey((e.getAction() == KeyEvent.ACTION_DOWN ? "DOWN " : e.getAction() == KeyEvent.ACTION_UP ? "UP   " : "MULTI ")
                + e.getKeyCode() + " " + KeyEvent.keyCodeToString(e.getKeyCode())
                + " rep=" + e.getRepeatCount() + " held=" + (e.getEventTime() - e.getDownTime()) + "ms"
                + " flags=0x" + Integer.toHexString(e.getFlags()) + " scan=" + e.getScanCode() + " page=" + page);
        return super.dispatchKeyEvent(e);
    }

    @Override
    public void onWindowFocusChanged(boolean has) {
        logKey("FOCUS " + has);
        super.onWindowFocusChanged(has);
    }

    @Override
    protected void onUserLeaveHint() {
        logKey("LEAVE");
        super.onUserLeaveHint();
    }

    static boolean isLeftKey(int k) {
        return k == KeyEvent.KEYCODE_PAGE_UP || k == KeyEvent.KEYCODE_DPAD_LEFT || k == KeyEvent.KEYCODE_DPAD_UP;
    }

    // 왼쪽 버튼: 짧게 = 이전 페이지, 길게(LONG_KEY_MS) = 메인 (2026-12-05 사용자 요청).
    // 크레마는 길게 누르면 시스템이 화면 새로고침에 버튼을 가져가 앱에 '뗌'이 안 온다(사용자 확인).
    // 그래서 누른 순간부터 시간을 재서, 그 안에 안 떼면 바로 메인으로 간다.
    static final long LONG_KEY_MS = 600;
    boolean leftDown, leftLongDone;
    final Runnable leftLong = new Runnable() {
        public void run() { leftDown = false; leftLongDone = true; backHome.run(); }
    };

    @Override
    public boolean onKeyUp(int keyCode, KeyEvent event) {
        if (isLeftKey(keyCode)) {
            handler.removeCallbacks(leftLong);
            if (leftDown && !leftLongDone) step(-1);
            leftDown = false;
            leftLongDone = false;
            return true;
        }
        return super.onKeyUp(keyCode, event);
    }

    @Override
    public boolean onKeyDown(int keyCode, KeyEvent event) {
        switch (keyCode) {
            case KeyEvent.KEYCODE_PAGE_UP: case KeyEvent.KEYCODE_DPAD_LEFT: case KeyEvent.KEYCODE_DPAD_UP:
                if (event.getRepeatCount() == 0) {
                    leftDown = true;
                    leftLongDone = false;
                    handler.removeCallbacks(leftLong);
                    handler.postDelayed(leftLong, LONG_KEY_MS);
                }
                return true; // 짧게: 뗄 때(onKeyUp) 이전 페이지, 길게: leftLong
            case KeyEvent.KEYCODE_PAGE_DOWN: case KeyEvent.KEYCODE_DPAD_RIGHT: case KeyEvent.KEYCODE_DPAD_DOWN:
                step(1); return true; // 사진 페이지에서도 버튼은 페이지 넘기기 (사진은 화면 탭으로, 2026-12-05 사용자 요청)
            default:
                // 모르는 키는 오른쪽 아래에 코드를 띄워 확인 (다음 상태 갱신 때 지워진다)
                right.setText("키 코드 " + keyCode + " (" + KeyEvent.keyCodeToString(keyCode) + ")");
                return super.onKeyDown(keyCode, event);
        }
    }

    void download(String url) {
        final Bitmap[] got = new Bitmap[PAGE_SUFFIX.length];
        String error = null;
        for (int i = 0; i < PAGE_SUFFIX.length; i++) {
            try {
                got[i] = fetchBitmap(pageUrl(url, i, monthOff, memoPage));
            } catch (Exception e) {
                if (i == 0) error = e.getClass().getSimpleName() + ": " + e.getMessage(); // 상태는 메인 그림 기준
            }
        }
        prefetch(url);
        final String err = error;
        final int code = downloadApk(); // 30분마다 새 버전이 있는지 확인 (APK가 작아서 통째로 받아 비교)
        runOnUiThread(new Runnable() {
            public void run() {
                loading = false;
                updateCode = code;
                String now = timeFmt.format(new Date());
                for (int i = 0; i < got.length; i++) if (got[i] != null) pics[i] = got[i]; // 실패하면 이전 그림 유지
                if (got[PHOTO_PAGE] != null) photoIdx = 1; // 사진은 새로 그린 첫 장부터
                fetchFailed = err != null;
                if (err == null) lastFetch = System.currentTimeMillis();
                fetchMsg = err == null ? now : "실패 " + now + " · " + err;
                showPage(available(page) ? page : 0);
                handler.removeCallbacks(fetch);
                handler.postDelayed(fetch, err == null ? OK_INTERVAL_MS : RETRY_MS);
                handler.post(wifiOff);
            }
        });
    }

    // 미리 받기 (2026-12-08 사용자 요청): 30분마다 와이파이를 켤 때 사진 6장, 달력 ±2개월(그림+날짜 json),
    // 포스트잇 ±2개월 모든 장을 앱 캐시 폴더에 받아 둔다. 넘기기·날짜 창은 이걸 읽어서 와이파이를 켜지 않는다.
    static final int MAX_MEMO_PAGES = 12;

    void prefetch(String url) {
        String photo = url.replace(".png", PAGE_SUFFIX[PHOTO_PAGE]);
        for (int i = 1; i <= PHOTO_COUNT; i++) saveCache(photo + (i == 1 ? "" : "_" + i) + ".png");
        for (int off = -MAX_MONTH; off <= MAX_MONTH; off++) {
            saveCache(pageUrl(url, CAL_PAGE, off, 1));
            saveCache(pageUrl(url, CAL_PAGE, off, 1).replace(".png", ".json"));
            for (int pg = 1; pg <= MAX_MEMO_PAGES; pg++) {
                int r = saveCache(pageUrl(url, MEMO_PAGE, off, pg));
                if (r < 0) break; // 네트워크 오류: 받아 둔 것을 그대로 둔다
                if (r == 0) { // 마지막 장 다음: 예전에 받아 둔 뒷장은 지운다
                    for (int k = pg + 1; k <= MAX_MEMO_PAGES; k++) cacheFile(pageUrl(url, MEMO_PAGE, off, k)).delete();
                    break;
                }
            }
        }
    }

    File cacheFile(String url) { return new File(getCacheDir(), url.substring(url.lastIndexOf('/') + 1)); }

    /** 1: 받아서 저장, 0: 서버에 없음(사본도 지움), -1: 오류(사본은 둔다) */
    int saveCache(String url) {
        File f = cacheFile(url), tmp = new File(f.getPath() + ".part");
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL(url + "?t=" + System.currentTimeMillis()).openConnection();
            c.setConnectTimeout(15000);
            c.setReadTimeout(30000);
            c.setUseCaches(false);
            int code = c.getResponseCode();
            if (code == 404) { f.delete(); return 0; }
            if (code != 200) return -1;
            InputStream in = c.getInputStream();
            OutputStream out = new FileOutputStream(tmp);
            try {
                byte[] buf = new byte[16384];
                for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
            } finally { in.close(); out.close(); }
            return tmp.renameTo(f) ? 1 : -1;
        } catch (Exception e) {
            return -1;
        } finally {
            if (c != null) c.disconnect();
            tmp.delete();
        }
    }

    /** 작업 스레드에서: 받아 둔 그림, 없으면 와이파이를 켜서 받는다. 못 받으면 null. */
    Bitmap cachedBitmap(String url) {
        File f = cacheFile(url);
        Bitmap b = f.exists() ? BitmapFactory.decodeFile(f.getPath()) : null;
        if (b != null) return b;
        waitWifi(0);
        try { return fetchBitmap(url); } catch (Exception e) { return null; }
    }

    String cachedText(String url) throws IOException {
        File f = cacheFile(url);
        if (!f.exists()) { waitWifi(0); return fetchText(url); }
        InputStream in = new java.io.FileInputStream(f);
        java.io.ByteArrayOutputStream out = new java.io.ByteArrayOutputStream();
        try {
            byte[] buf = new byte[8192];
            for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
        } finally { in.close(); }
        return out.toString("UTF-8");
    }

    /** 달력·포스트잇은 보고 있는 달과 장의 그림 주소. 이번 달은 꼬리 없음, 다른 달은 _m1·_p2, 포스트잇 2장째부터 _2. */
    static String pageUrl(String url, int p, int off, int pg) {
        String tail = PAGE_SUFFIX[p];
        if (p == CAL_PAGE || p == MEMO_PAGE) {
            if (off != 0) tail += (off > 0 ? "_p" : "_m") + Math.abs(off);
            if (p == MEMO_PAGE && pg > 1) tail += "_" + pg;
        }
        return url.replace(".png", tail + ".png");
    }

    /** 사진 페이지 d = 1: 다음 장, -1: 이전 장 (서버의 crema_photo_N.png, 끝에서 돌아감). 없으면(서버가 덜 그렸으면) 첫 장으로. */
    void nextPhoto(int d) {
        final int want = (photoIdx - 1 + d + PHOTO_COUNT) % PHOTO_COUNT + 1;
        final String base = prefs.getString("url", DEFAULT_URL).replace(".png", PAGE_SUFFIX[PHOTO_PAGE]);
        new Thread(new Runnable() {
            public void run() {
                Bitmap b = null;
                int got = want;
                b = cachedBitmap(base + (want == 1 ? "" : "_" + want) + ".png");
                if (b == null && want != 1) {
                    got = 1;
                    b = cachedBitmap(base + ".png");
                }
                final Bitmap bmp = b;
                final int idx = got;
                runOnUiThread(new Runnable() {
                    public void run() {
                        if (bmp == null || page != PHOTO_PAGE) return;
                        pics[PHOTO_PAGE] = bmp;
                        photoIdx = idx;
                        showPage(PHOTO_PAGE); // 사진이 바뀌었으니 잔상 지우기(deghost)도 한다
                    }
                });
            }
        }).start();
    }

    /** 달력·포스트잇의 다른 달/장을 받아서 보여 준다. 포스트잇 장이 없으면(마지막 장 다음) 1장으로. */
    void openSub(final int p, final int off, final int pg) {
        final String url = prefs.getString("url", DEFAULT_URL);
        new Thread(new Runnable() {
            public void run() {
                Bitmap b = null;
                int got = pg;
                // 1장은 받아 뒀는데 이 장이 없으면 마지막 장 다음이다: 와이파이 켜지 않고 1장으로
                boolean past = pg > 1 && cacheFile(pageUrl(url, p, off, 1)).exists() && !cacheFile(pageUrl(url, p, off, pg)).exists();
                b = past ? null : cachedBitmap(pageUrl(url, p, off, pg)); // 없으면 아래에서 1장으로
                if (b == null && pg > 1) {
                    got = 1;
                    b = cachedBitmap(pageUrl(url, p, off, 1));
                }
                final Bitmap bmp = b;
                final int page1 = got;
                runOnUiThread(new Runnable() {
                    public void run() {
                        if (bmp == null) { right.setText(PAGE_NAME[p] + " 그림을 못 받았어요"); return; }
                        pics[p] = bmp;
                        monthOff = off;
                        memoPage = page1;
                        showPage(p);
                    }
                });
            }
        }).start();
    }

    /** 달력에서 누른 칸의 날짜 내용을 창으로. 서버의 crema_cal{꼬리}.json (칸 자리 + 날마다 근무·일정 전부). */
    void showDay(final float ix, final float iy) {
        final String url = pageUrl(prefs.getString("url", DEFAULT_URL), CAL_PAGE, monthOff, 1).replace(".png", ".json");
        new Thread(new Runnable() {
            public void run() {
                String title = null, body = null;
                try {
                    org.json.JSONObject j = new org.json.JSONObject(cachedText(url));
                    int col = (int) Math.floor((ix - j.getDouble("x")) / j.getDouble("cw"));
                    int row = (int) Math.floor((iy - j.getDouble("gy")) / j.getDouble("rh"));
                    int day = row * 7 + col - j.getInt("lead") + 1;
                    org.json.JSONObject d = col < 0 || col > 6 || row < 0 ? null : j.getJSONObject("days").optJSONObject(String.valueOf(day));
                    if (d == null) return; // 칸 밖(머리·빈칸)
                    String[] wd = {"일", "월", "화", "수", "목", "금", "토"};
                    StringBuilder b = new StringBuilder();
                    if (d.optString("hol").length() > 0) b.append("공휴일: ").append(d.optString("hol")).append('\n');
                    org.json.JSONArray ev = d.optJSONArray("events");
                    for (int i = 0; ev != null && i < ev.length(); i++) b.append("• ").append(ev.optString(i)).append('\n');
                    if (b.length() == 0) b.append("일정 없음");
                    title = j.getInt("month") + "월 " + day + "일 (" + wd[(day - 1 + j.getInt("lead")) % 7] + ")"
                            + (d.optString("name").length() > 0 ? " · " + d.optString("name") : "");
                    body = b.toString().trim();
                } catch (Exception e) {
                    title = "날짜 내용을 못 받았어요";
                    body = e.getClass().getSimpleName() + ": " + e.getMessage();
                }
                final String t = title, m = body;
                runOnUiThread(new Runnable() {
                    public void run() {
                        final AlertDialog dlg = new AlertDialog.Builder(MainActivity.this).setTitle(t).setMessage(m).show();
                        dlg.setCanceledOnTouchOutside(true);
                        handler.postDelayed(new Runnable() { public void run() { if (dlg.isShowing()) dlg.dismiss(); } }, DAY_MS);
                    }
                });
            }
        }).start();
    }
    static final long DAY_MS = 15 * 1000L; // 날짜 창이 저절로 닫히는 시간

    static String fetchText(String url) throws IOException {
        HttpURLConnection c = (HttpURLConnection) new URL(url + "?t=" + System.currentTimeMillis()).openConnection();
        try {
            c.setConnectTimeout(10000);
            c.setReadTimeout(15000);
            c.setUseCaches(false);
            if (c.getResponseCode() != 200) throw new IOException("HTTP " + c.getResponseCode());
            InputStream in = c.getInputStream();
            java.io.ByteArrayOutputStream out = new java.io.ByteArrayOutputStream();
            try {
                byte[] buf = new byte[8192];
                for (int n; (n = in.read(buf)) > 0; ) out.write(buf, 0, n);
            } finally { in.close(); }
            return out.toString("UTF-8");
        } finally { c.disconnect(); }
    }

    /** 수신 서버: GET /page/cal, /next, /prev, /month/next, /month/prev, /memo/next, /light, /refresh */
    void startServer() {
        new Thread(new Runnable() {
            public void run() {
                try {
                    server = new java.net.ServerSocket();
                    server.setReuseAddress(true); // 앱이 다시 켜질 때 포트가 아직 묶여 있어도 열리게
                    server.bind(new java.net.InetSocketAddress(PORT));
                    while (!server.isClosed()) {
                        java.net.Socket c = server.accept();
                        try {
                            c.setSoTimeout(3000);
                            String line = new java.io.BufferedReader(new java.io.InputStreamReader(c.getInputStream())).readLine();
                            String[] parts = line == null ? new String[0] : line.split(" ");
                            final String path = parts.length > 1 ? parts[1].split("\\?")[0] : "";
                            if (path.equals("/keys")) { // 진단: 앱이 받은 키·포커스 기록 (버튼 길게 누르기 조사, 2026-12-05)
                                c.getOutputStream().write(("HTTP/1.0 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\n\r\n"
                                        + keyLogText()).getBytes("UTF-8"));
                                continue;
                            }
                            final boolean ok = command(path, true);
                            c.getOutputStream().write(((ok ? "HTTP/1.0 200 OK" : "HTTP/1.0 404 Not Found")
                                    + "\r\nContent-Type: text/plain\r\n\r\n" + (ok ? "ok" : "unknown") + "\n").getBytes("UTF-8"));
                            if (ok) handler.post(new Runnable() { public void run() { command(path, false); } });
                        } catch (IOException ignored) {
                        } finally { try { c.close(); } catch (IOException ignored) { } }
                    }
                } catch (IOException e) {
                    final String m = e.getMessage();
                    handler.post(new Runnable() { public void run() { right.setText("수신 서버 실패: " + m); } });
                }
            }
        }).start();
    }

    /** check=true면 아는 명령인지만 본다(서버 스레드), false면 UI 스레드에서 실행. */
    boolean command(String path, boolean check) {
        if (path.startsWith("/page/")) {
            String key = path.substring(6);
            for (int i = 0; i < PAGE_KEY.length; i++) {
                if (!PAGE_KEY[i].equals(key)) continue;
                if (check) return true;
                goPage(i);
                return true;
            }
            return false;
        }
        int sub = page == MEMO_PAGE ? MEMO_PAGE : CAL_PAGE; // 달 넘기기는 보고 있는 쪽, 다른 페이지면 이번 달 달력부터
        if (path.equals("/next")) { if (!check) step(1); }
        else if (path.equals("/prev")) { if (!check) step(-1); }
        else if (path.equals("/month/next")) { if (!check) openSub(sub, page == sub ? Math.min(MAX_MONTH, monthOff + 1) : 0, 1); }
        else if (path.equals("/month/prev")) { if (!check) openSub(sub, page == sub ? Math.max(-MAX_MONTH, monthOff - 1) : 0, 1); }
        else if (path.equals("/memo/next")) { if (!check) openSub(MEMO_PAGE, page == MEMO_PAGE ? monthOff : 0, page == MEMO_PAGE ? memoPage + 1 : 1); }
        else if (path.equals("/light")) { if (!check) setLight(!lightOn); }
        else if (path.equals("/refresh")) { if (!check) { handler.removeCallbacks(fetch); handler.post(fetch); } }
        else return false;
        return true;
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

    // 홈 화면으로 쓰면 뒤로가기로 나갈 곳이 없으므로 무시. 나가기는 5초 눌러 메뉴에서.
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
