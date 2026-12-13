# NKUL pour Android — bibliothèques natives.
# libopus : le codec des appels (24 kbit/s au lieu de 256 en PCM). Les sources
# officielles sont récupérées et vérifiées (empreinte SHA-256) à la construction.
# Auteur : Metsiem Éric Gabriel
cmake_minimum_required(VERSION 3.18)
project(nkul_natif C)

include(FetchContent)
set(BUILD_SHARED_LIBS ON CACHE BOOL "" FORCE)
set(OPUS_BUILD_SHARED_LIBRARY ON CACHE BOOL "" FORCE)
set(OPUS_BUILD_PROGRAMS OFF CACHE BOOL "" FORCE)
set(OPUS_BUILD_TESTING OFF CACHE BOOL "" FORCE)
set(OPUS_INSTALL_PKG_CONFIG_MODULE OFF CACHE BOOL "" FORCE)
set(OPUS_INSTALL_CMAKE_CONFIG_MODULE OFF CACHE BOOL "" FORCE)

FetchContent_Declare(opus
    URL https://github.com/xiph/opus/releases/download/v1.5.2/opus-1.5.2.tar.gz
    URL_HASH SHA256=65c1d2f78b9f2fb20082c38cbe47c951ad5839345876e46941612ee87f9a7ce1)
FetchContent_MakeAvailable(opus)

# Pages de 16 Ko (téléphones récents sous Android 15 et 16)
target_link_options(opus PRIVATE "-Wl,-z,max-page-size=16384")
