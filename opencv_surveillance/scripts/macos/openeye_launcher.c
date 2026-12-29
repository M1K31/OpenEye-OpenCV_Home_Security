/* Copyright (c) 2025-2026 Smart Industries LLC (Mikel Smart)
 * This file is part of OpenEye-OpenCV_Home_Security
 *
 * Runs Python under OpenEye's own name. See build-service-launcher.sh. */
#include <Python.h>

int main(int argc, char **argv)
{
    return Py_BytesMain(argc, argv);
}
