// NKUL pour Android — module de l'application.
//
// Le noyau Python de NKUL (code/nkul/nkul) est recopié tel quel dans l'APK :
// même protocole, même chiffrement, mêmes commandes que sous Windows et Linux.
// Chaquopy l'exécute ; l'écran est écrit en Kotlin.
plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("com.chaquo.python")
}

// La version de l'application suit celle du noyau (nkul/__init__.py).
val noyauSource = rootProject.file("../nkul/nkul")
val versionNoyau: String = Regex("__version__\\s*=\\s*\"([^\"]+)\"")
    .find(File(noyauSource, "__init__.py").readText())?.groupValues?.get(1) ?: "0.0.0"
// Révision de l'application Android pour une même version du noyau : à
// augmenter à chaque APK publié, pour qu'Android accepte la mise à jour.
val revisionAndroid = 26
val versionCodeCalcule: Int = versionNoyau.split(".").map { it.toIntOrNull() ?: 0 }
    .let { (it.getOrElse(0) { 0 } * 10000) + (it.getOrElse(1) { 0 } * 100) + it.getOrElse(2) { 0 } }
    .let { it * 100 + revisionAndroid }

android {
    namespace = "cm.umutum.nkul"
    compileSdk = 35

    defaultConfig {
        applicationId = "cm.umutum.nkul"
        minSdk = 26
        targetSdk = 34
        versionCode = versionCodeCalcule
        versionName = "$versionNoyau-a$revisionAndroid"
        externalNativeBuild {
            cmake {
                arguments += listOf("-DANDROID_SUPPORT_FLEXIBLE_PAGE_SIZES=ON")
            }
        }
        ndk {
            // Téléphones (arm64) et émulateurs (x86_64)
            abiFilters += listOf("arm64-v8a", "x86_64")
        }
    }

    buildTypes {
        getByName("release") {
            isMinifyEnabled = false
        }
        getByName("debug") {
            applicationIdSuffix = ".essai"
            versionNameSuffix = "-essai"
        }
    }

    // libopus, compilée avec le NDK (voir src/main/cpp/CMakeLists.txt)
    ndkVersion = "27.2.12479018"
    externalNativeBuild {
        cmake {
            path = file("src/main/cpp/CMakeLists.txt")
            version = "3.22.1"
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
    sourceSets {
        getByName("main") {
            java.srcDirs("src/main/kotlin")
        }
    }
    testOptions {
        unitTests.isIncludeAndroidResources = true
    }
    packaging {
        resources.excludes += listOf("META-INF/*.kotlin_module")
    }
}

// Recopie du noyau : on écarte l'interface Qt (PyQt n'existe pas sur Android),
// les tests et les caches. La console, elle, est conservée : ses 95 commandes
// servent à l'écran « Console » de l'application.
val dossierNoyau = "build/noyau-python"
val copierNoyau by tasks.registering(Sync::class) {
    from(noyauSource) {
        exclude("ui/qt/**", "ui/gui/**", "**/__pycache__/**", "**/*.pyc", "tests/**")
    }
    into(file("$dossierNoyau/nkul"))
}
tasks.matching { it.name.startsWith("merge") && it.name.contains("PythonSources") }
    .configureEach { dependsOn(copierNoyau) }
tasks.named("preBuild") { dependsOn(copierNoyau) }

chaquopy {
    defaultConfig {
        version = "3.11"
        System.getenv("NKUL_BUILD_PYTHON")?.let { buildPython(it) }
        pip {
            // Versions figées : celles que Chaquopy fournit en paquets Android
            // (arm64 et x86_64) et que l'épreuve du noyau a validées sur PC.
            // argon2 25.1 et multidict/frozenlist purs : bibliothèques alignées
            // sur les pages de 16 Ko (téléphones récents sous Android 15-16).
            install("PyNaCl==1.5.0")
            install("cryptography==42.0.8")
            install("cffi==1.17.1")
            install("argon2-cffi==25.1.0")
            install("argon2-cffi-bindings==21.2.0")
            install("cbor2==5.9.0")
            install("aiohttp==3.10.10")
            install("multidict==6.1.0")
            install("frozenlist==1.5.0")
            install("yarl==1.25.1")
            install("propcache==0.5.4")
            install("kademlia==2.2.3")
            install("pyspellchecker==0.9.1")      // correcteur hors ligne (fr, en), comme sur PC
        }
    }
    sourceSets {
        getByName("main") {
            srcDir("src/main/python")
            srcDir(dossierNoyau)
        }
    }
}

dependencies {
    // Lecture du code QR des cartes d'identité (caméra) et dessin de la nôtre
    implementation("com.journeyapps:zxing-android-embedded:4.3.0")
    implementation("com.google.zxing:core:3.5.3")
    // zxing-android-embedded appelle androidx.core (ContextCompat) pour la permission caméra
    // sans le déclarer : sans lui, l'écran de scan plantait à l'ouverture.
    implementation("androidx.core:core:1.13.1")

    // Parcours des écrans sur la JVM (Robolectric), sans téléphone ni émulateur
    testImplementation("junit:junit:4.13.2")
    testImplementation("org.robolectric:robolectric:4.14.1")
}

// La version publiée est signée par GitHub Actions (-Pandroid.injected.signing.*),
// avec les secrets du dépôt : aucune clé n'est jamais dans les sources.
