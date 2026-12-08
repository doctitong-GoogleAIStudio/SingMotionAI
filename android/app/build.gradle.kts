import java.util.Properties

// AGP 9 compiles Kotlin itself (built-in Kotlin), so no Kotlin plugin is applied here.
plugins {
    alias(libs.plugins.android.application)
}

// The cloud API address and app key, from server.properties (git-ignored):
//   apiUrl=https://<workspace>--singmotion-api.us-east.modal.run
//   apiToken=<SINGMOTION_API_TOKEN from the PC's .env>
val server = Properties().apply {
    rootProject.file("server.properties").takeIf { it.exists() }?.inputStream()?.use { load(it) }
}
fun quoted(s: String) = "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

android {
    namespace = "com.aivicventures.singmotion"
    compileSdk = 37

    defaultConfig {
        applicationId = "com.aivicventures.singmotion"
        minSdk = 29
        targetSdk = 36
        versionCode = 3
        versionName = "0.2.0"
        buildConfigField("String", "API_URL", quoted(server.getProperty("apiUrl", "")))
        buildConfigField("String", "API_TOKEN", quoted(server.getProperty("apiToken", "")))
    }

    // Release key from keystore.properties (git-ignored); without it the release build uses the debug key.
    val keyProps = Properties().apply {
        rootProject.file("keystore.properties").takeIf { it.exists() }?.inputStream()?.use { load(it) }
    }
    signingConfigs {
        if (keyProps.isNotEmpty()) create("release") {
            storeFile = rootProject.file(keyProps.getProperty("storeFile"))
            storePassword = keyProps.getProperty("storePassword")
            keyAlias = keyProps.getProperty("keyAlias")
            keyPassword = keyProps.getProperty("keyPassword")
        }
    }
    buildTypes {
        release {
            signingConfig = signingConfigs.findByName("release") ?: signingConfigs.getByName("debug")
            isMinifyEnabled = false
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildFeatures { buildConfig = true }
}

// A build without the server settings would install but could never reach the cloud.
tasks.named("preBuild") {
    doFirst {
        check(server.getProperty("apiUrl", "").startsWith("https://") && server.getProperty("apiToken", "").isNotBlank()) {
            "android/server.properties needs apiUrl=https://... and apiToken=... (see app/build.gradle.kts)"
        }
    }
}

kotlin { compilerOptions { jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.JVM_17) } }

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.activity.ktx)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.kotlinx.coroutines.android)
    implementation(libs.material)
}
