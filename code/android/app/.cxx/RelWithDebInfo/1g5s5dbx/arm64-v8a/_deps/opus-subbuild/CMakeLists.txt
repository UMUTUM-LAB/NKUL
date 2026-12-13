# Distributed under the OSI-approved BSD 3-Clause License.  See accompanying
# file Copyright.txt or https://cmake.org/licensing for details.

cmake_minimum_required(VERSION 3.22.1-g37088a8)

# We name the project and the target for the ExternalProject_Add() call
# to something that will highlight to the user what we are working on if
# something goes wrong and an error message is produced.

project(opus-populate NONE)



include(ExternalProject)
ExternalProject_Add(opus-populate
                     "UPDATE_DISCONNECTED" "False" "URL" "https://github.com/xiph/opus/releases/download/v1.5.2/opus-1.5.2.tar.gz" "URL_HASH" "SHA256=65c1d2f78b9f2fb20082c38cbe47c951ad5839345876e46941612ee87f9a7ce1"
                    SOURCE_DIR          "/home/claude/nkul/code/android/app/.cxx/RelWithDebInfo/1g5s5dbx/arm64-v8a/_deps/opus-src"
                    BINARY_DIR          "/home/claude/nkul/code/android/app/.cxx/RelWithDebInfo/1g5s5dbx/arm64-v8a/_deps/opus-build"
                    CONFIGURE_COMMAND   ""
                    BUILD_COMMAND       ""
                    INSTALL_COMMAND     ""
                    TEST_COMMAND        ""
                    USES_TERMINAL_DOWNLOAD  YES
                    USES_TERMINAL_UPDATE    YES
)


