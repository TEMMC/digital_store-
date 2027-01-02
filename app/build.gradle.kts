plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.metmc.digitalstore"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.metmc.digitalstore"
        minSdk = 24
        targetSdk = 35
        versionCode = 6
        versionName = "3.3.0"
        buildConfigField("String", "REMOTE_SERVER_URL", "\"${System.getenv("MT_REMOTE_SERVER_URL") ?: "https://digital-store-5kvo.onrender.com"}\"")
        ndk { abiFilters += listOf("arm64-v8a") }
    }

    buildFeatures { buildConfig = true }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }

    sourceSets.getByName("main").assets.srcDir(layout.buildDirectory.dir("generated/marketplaceAssets"))
}

