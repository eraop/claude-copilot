#import <Cocoa/Cocoa.h>
#include <Python.h>
#include <stdio.h>
#include <stdlib.h>

static NSString *const claude_desktop_bundle_id = @"com.anthropic.claudefordesktop";

static PyObject *apply_window_appearance(PyObject *module, PyObject *unused)
{
    (void)module;
    (void)unused;
    NSAppearance *appearance = [NSAppearance appearanceNamed:NSAppearanceNameDarkAqua];
    NSApp.appearance = appearance;
    for (NSWindow *window in NSApp.windows) {
        if ([window.title isEqualToString:@"Claude Copilot"]) {
            window.appearance = appearance;
            window.titleVisibility = NSWindowTitleHidden;
        }
    }
    Py_RETURN_NONE;
}

static BOOL claude_desktop_is_running(void)
{
    for (NSRunningApplication *application in
         [NSRunningApplication runningApplicationsWithBundleIdentifier:claude_desktop_bundle_id]) {
        if (!application.terminated) {
            return YES;
        }
    }
    return NO;
}

static PyObject *claude_desktop_running(PyObject *module, PyObject *unused)
{
    (void)module;
    (void)unused;
    @autoreleasepool {
        return PyBool_FromLong(claude_desktop_is_running());
    }
}

static const char *request_claude_desktop_quit(const char *bundle_path)
{
    @autoreleasepool {
        NSString *path = [NSString stringWithUTF8String:bundle_path];
        if (!path.isAbsolutePath) {
            return "Expected an absolute Claude Desktop bundle path.";
        }
        NSURL *expected = [NSURL fileURLWithPath:path isDirectory:YES];
        NSString *expected_path = expected.URLByResolvingSymlinksInPath.URLByStandardizingPath.path;
        NSArray<NSRunningApplication *> *running =
            [NSRunningApplication runningApplicationsWithBundleIdentifier:claude_desktop_bundle_id];

        // Verify every running instance before sending any quit requests.
        for (NSRunningApplication *application in running) {
            if (application.terminated) {
                continue;
            }
            NSString *running_path =
                application.bundleURL.URLByResolvingSymlinksInPath.URLByStandardizingPath.path;
            if (![running_path isEqualToString:expected_path]) {
                return "Another copy of Claude Desktop is running. Quit it manually.";
            }
        }
        for (NSRunningApplication *application in running) {
            if (!application.terminated && ![application terminate] && !application.terminated) {
                return "Could not request a normal Claude Desktop quit.";
            }
        }

        NSTimeInterval deadline = NSProcessInfo.processInfo.systemUptime + 8.0;
        while (claude_desktop_is_running()) {
            NSTimeInterval remaining = deadline - NSProcessInfo.processInfo.systemUptime;
            if (remaining <= 0) {
                return "Claude Desktop did not quit within 8 seconds.";
            }
            [NSThread sleepForTimeInterval:MIN(remaining, 0.1)];
        }
        return NULL;
    }
}

static PyObject *quit_claude_desktop(PyObject *module, PyObject *arguments)
{
    (void)module;
    const char *path;
    if (!PyArg_ParseTuple(arguments, "s:quit_claude_desktop", &path)) {
        return NULL;
    }

    const char *error;
    Py_BEGIN_ALLOW_THREADS
    error = request_claude_desktop_quit(path);
    Py_END_ALLOW_THREADS
    if (error) {
        PyErr_SetString(PyExc_OSError, error);
        return NULL;
    }
    Py_RETURN_NONE;
}

static PyMethodDef native_methods[] = {
    {"apply_window_appearance", apply_window_appearance, METH_NOARGS, NULL},
    {"claude_desktop_running", claude_desktop_running, METH_NOARGS, NULL},
    {"quit_claude_desktop", quit_claude_desktop, METH_VARARGS, NULL},
    {NULL, NULL, 0, NULL},
};

static struct PyModuleDef native_module = {
    PyModuleDef_HEAD_INIT,
    .m_name = "_claude_copilot_native",
    .m_size = -1,
    .m_methods = native_methods,
};

static PyObject *initialize_native_module(void)
{
    return PyModule_Create(&native_module);
}

static int report_startup_failure(NSString *details)
{
    fprintf(stderr, "Claude Copilot: %s\n", details.UTF8String);
    NSApplication *application = [NSApplication sharedApplication];
    [application setActivationPolicy:NSApplicationActivationPolicyRegular];
    NSAlert *alert = [[NSAlert alloc] init];
    alert.alertStyle = NSAlertStyleCritical;
    alert.messageText = @"Could Not Open Claude Copilot";
    alert.informativeText = details;
    [alert runModal];
    return 1;
}

static int run_window(NSString *home, NSString *interpreter, NSString *resources)
{
    if (PyImport_AppendInittab("_claude_copilot_native", initialize_native_module) == -1) {
        return report_startup_failure(@"Could not initialize the native window module.");
    }
    PyConfig config;
    PyConfig_InitIsolatedConfig(&config);
    config.parse_argv = 0;
    config.site_import = 0;
    config.write_bytecode = 0;
    config.install_signal_handlers = 1;

    NSString *script = [resources stringByAppendingPathComponent:@"claude_copilot_gui.py"];
    char *arguments[] = {(char *)script.fileSystemRepresentation};
    PyStatus status = PyConfig_SetBytesArgv(&config, 1, arguments);
    if (!PyStatus_Exception(status)) {
        status = PyConfig_SetBytesString(&config, &config.home, home.fileSystemRepresentation);
    }
    if (!PyStatus_Exception(status)) {
        status = PyConfig_SetBytesString(&config, &config.executable,
                                         interpreter.fileSystemRepresentation);
    }
    if (!PyStatus_Exception(status)) {
        status = PyConfig_SetBytesString(&config, &config.program_name,
                                         interpreter.fileSystemRepresentation);
    }
    if (!PyStatus_Exception(status)) {
        status = PyConfig_SetString(&config, &config.run_module, L"claude_copilot_gui");
    }
    if (!PyStatus_Exception(status)) {
        status = Py_InitializeFromConfig(&config);
    }
    PyConfig_Clear(&config);

    if (PyStatus_Exception(status)) {
        NSString *details = status.err_msg ? [NSString stringWithUTF8String:status.err_msg] : nil;
        return report_startup_failure(details ?: @"Could not initialize the bundled Python runtime.");
    }

    // Keep application imports inside the bundle and preserve the interpreter for worker launches.
    PyObject *resource_path = PyUnicode_DecodeFSDefault(resources.fileSystemRepresentation);
    PyObject *module_path = PySys_GetObject("path");
    int path_failed = !resource_path || !module_path || PyList_Insert(module_path, 0, resource_path) < 0;
    Py_XDECREF(resource_path);
    if (path_failed) {
        PyErr_Print();
        Py_FinalizeEx();
        return report_startup_failure(@"Could not read the bundled interface files.");
    }

    return Py_RunMain();
}

static void configure_tk(NSString *home, NSFileManager *files)
{
    NSString *tcl = [home stringByAppendingPathComponent:
        @"Frameworks/Tcl.framework/Resources/Scripts"];
    NSString *tk = [home stringByAppendingPathComponent:
        @"Frameworks/Tk.framework/Resources/Scripts"];
    setenv("TCL_LIBRARY", tcl.fileSystemRepresentation, 1);
    setenv("TK_LIBRARY", tk.fileSystemRepresentation, 1);
    if (!getenv("SSL_CERT_FILE") && [files isReadableFileAtPath:@"/etc/ssl/cert.pem"]) {
        setenv("SSL_CERT_FILE", "/etc/ssl/cert.pem", 0);
    }
}

int main(void)
{
    @autoreleasepool {
        NSBundle *bundle = NSBundle.mainBundle;
        NSString *home = [bundle.privateFrameworksPath
            stringByAppendingPathComponent:@"Python.framework/Versions/Current"];
        NSString *interpreter = [home stringByAppendingPathComponent:
            @"Resources/Python.app/Contents/MacOS/Python"];
        NSString *resources = bundle.resourcePath;
        NSFileManager *files = NSFileManager.defaultManager;
        if (!interpreter || ![files isExecutableFileAtPath:interpreter] ||
            !resources || ![files fileExistsAtPath:[resources stringByAppendingPathComponent:@"claude_copilot_gui.py"]]) {
            return report_startup_failure(@"The app is incomplete. Reinstall it from the disk image.");
        }
        if ([files.currentDirectoryPath isEqualToString:@"/"]) {
            [files changeCurrentDirectoryPath:NSHomeDirectory()];
        }
        // Framework stub variables may otherwise replace sys.executable even in isolated mode.
        unsetenv("PYTHONEXECUTABLE");
        unsetenv("__PYVENV_LAUNCHER__");
        configure_tk(home, files);
        return run_window(home, interpreter, resources);
    }
}
