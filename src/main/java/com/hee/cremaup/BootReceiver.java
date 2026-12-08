package com.hee.cremaup;

import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;

public class BootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context c, Intent i) {
        if (MainActivity.MORNING.equals(i.getAction())) { // 아침 7시 알람: 잠든 화면을 켠다
            ((android.os.PowerManager) c.getSystemService(Context.POWER_SERVICE)).newWakeLock(
                    android.os.PowerManager.FULL_WAKE_LOCK | android.os.PowerManager.ACQUIRE_CAUSES_WAKEUP, "crema-up:morning")
                    .acquire(10000);
        }
        c.startActivity(new Intent(c, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK));
    }
}
