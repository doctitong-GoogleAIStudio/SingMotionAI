import java.util.Properties

// AGP 9 compiles Kotlin itself (built-in Kotlin), so no Kotlin plugin is applied here.
plugins {
    alias(libs.plugins.android.application)
}

// The cloud API address and the developer's app key, from server.properties (git-ignored):
//   apiUrl=https://<workspace>--singmotion-api.us-east.modal.run
//   apiToken=<SINGMOTION_API_TOKEN from the PC's .env>   (developer builds only: owner mode, no sign-in)
// Store builds for Google Play: `-Pstore` leaves the key out; customers sign in with Google.
val server = Properties().apply {
    rootProject.file("server.properties").takeIf { it.exists() }?.inputStream()?.use { load(it) }
}
val storeBuild = providers.gradleProperty("store").isPresent
fun quoted(s: String) = "\"" + s.replace("\\", "\\\\").replace("\"", "\\\"") + "\""

android {
    namespace = "com.aivicventures.singmotion"
    compileSdk = 37

    defaultConfig {
        applicationId = "com.aivicventures.singmotion"
        minSdk = 29
        targetSdk = 36
        versionCode = 5
        versionName = "0.4.0"
        buildConfigField("String", "API_URL", quoted(server.getProperty("apiUrl", "")))
        buildConfigField("String", "API_TOKEN", quoted(if (storeBuild) "" else server.getProperty("apiToken", "")))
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
    // the privacy policy and terms shown in the app (copied from ../docs at build time, see copyPolicies)
    sourceSets.getByName("main").assets.directories.add("build/generated/policies")
}

val copyPolicies = tasks.register<Copy>("copyPolicies") {
    from(rootProject.file("../docs")) { include("privacy-policy.md", "terms-of-service.md") }
    into(layout.buildDirectory.dir("generated/policies/policies"))
}

// A build without the server address would install but could never reach the cloud.
tasks.named("preBuild") {
    dependsOn(copyPolicies)
    doFirst {
        check(server.getProperty("apiUrl", "").startsWith("https://")) {
            "android/server.properties needs apiUrl=https://... (see app/build.gradle.kts)"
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
    implementation(libs.androidx.credentials)        // Sign in with Google (Credential Manager)
    implementation(libs.androidx.credentials.play)
    implementation(libs.googleid)
    implementation(libs.billing)                     // Google Play Billing: plans and extra videos
}
