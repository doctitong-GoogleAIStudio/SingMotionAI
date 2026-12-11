package com.aivicventures.singmotion

import android.app.Application
import androidx.appcompat.app.AppCompatDelegate

/** Applies the saved light / dark choice before any screen is created, so the whole window uses it. */
class SingMotionApp : Application() {
    override fun onCreate() {
        super.onCreate()
        val mode = getSharedPreferences("singmotion", MODE_PRIVATE)
            .getInt("night_mode", AppCompatDelegate.MODE_NIGHT_FOLLOW_SYSTEM)
        AppCompatDelegate.setDefaultNightMode(mode)
    }
}
