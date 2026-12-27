#import <AppKit/AppKit.h>
#import <WebKit/WebKit.h>

@interface PlugScribeDelegate : NSObject <NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate>
@property(nonatomic,strong) NSWindow *window;
@property(nonatomic,strong) WKWebView *webView;
@property(nonatomic,strong) NSStatusItem *statusItem;
@property(nonatomic,strong) NSMenuItem *statusLine;
@property(nonatomic,copy) NSString *statusKey;
@property(nonatomic,copy) NSString *statusImageKey;
@property(nonatomic,copy) NSString *menuLanguage;
@property(nonatomic,strong) NSTimer *languageTimer;
@property(nonatomic,strong) NSTask *task;
@property(nonatomic,copy) NSString *pythonPath;
@property(nonatomic,copy) NSString *appRoot;
@property(nonatomic,copy) NSString *runtimeDir;
@property(nonatomic,copy) NSString *supportDir;
@property(nonatomic,copy) NSString *logDir;
@property(nonatomic,copy) NSString *cacheDir;
@property(nonatomic,copy) NSString *pendingSwapMarker;
@property(nonatomic,copy) NSString *userExitMarker;
@property(nonatomic,strong) NSFileHandle *logHandle;
@property(nonatomic,assign) BOOL activeWork;
@property(nonatomic,assign) BOOL quitting;
@property(nonatomic,assign) BOOL quitApproved;
@property(nonatomic,assign) NSUInteger startupAttempts;
@property(nonatomic,assign) NSUInteger restartAttempts;
@property(nonatomic,copy) NSString *lastLaunchError;
@end

@implementation PlugScribeDelegate
- (NSString *)uiLanguage {
    NSString *path = [self.supportDir stringByAppendingPathComponent:@"config.json"];
    NSData *data = [NSData dataWithContentsOfFile:path];
    if (!data) return nil;
    NSDictionary *config = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
    if (![config isKindOfClass:[NSDictionary class]]) return nil;
    NSString *language = config[@"ui_language"];
    if (![language isKindOfClass:[NSString class]]) return nil;
    if ([language isEqualToString:@"en"] || [language isEqualToString:@"zh-CN"]) return language;
    return nil;
}
- (BOOL)usesEnglish {
    return [[self uiLanguage] hasPrefix:@"en"];
}
- (NSString *)localized:(NSString *)chinese english:(NSString *)english {
    return [self usesEnglish] ? english : chinese;
}
- (NSString *)statusTextForKey:(NSString *)key {
    if ([key isEqualToString:@"startup_failed"]) return [self localized:@"状态：启动失败" english:@"Status: Startup failed"];
    if ([key isEqualToString:@"stopped"]) return [self localized:@"状态：已停止" english:@"Status: Stopped"];
    if ([key isEqualToString:@"disconnected"]) return [self localized:@"状态：连接中断" english:@"Status: Disconnected"];
    if ([key isEqualToString:@"processing"]) return [self localized:@"状态：处理中" english:@"Status: Processing"];
    if ([key isEqualToString:@"idle"]) return [self localized:@"状态：空闲" english:@"Status: Idle"];
    if ([key isEqualToString:@"quitting"]) return [self localized:@"状态：正在退出" english:@"Status: Quitting"];
    if ([key isEqualToString:@"restarting"]) return [self localized:@"状态：正在重启服务" english:@"Status: Restarting service"];
    if ([key isEqualToString:@"gave_up"]) return [self localized:@"状态：已停止（自动重启已放弃）" english:@"Status: Stopped (auto-restart gave up)"];
    return [self localized:@"状态：正在启动" english:@"Status: Starting"];
}
- (void)applyStatusKey:(NSString *)key {
    if (!key) return;
    if (self.statusKey && [self.statusKey isEqualToString:key]) {
        [self refreshStatusImage];
        return;
    }
    self.statusKey = key;
    if (self.statusLine) self.statusLine.title = [self statusTextForKey:key];
    [self refreshStatusImage];
}
// The icon lives on the status item, while the first state is recorded before
// that item exists. The image is therefore refreshed on its own so the menu
// bar always shows the icon for the current state.
- (void)refreshStatusImage {
    if (!self.statusItem || !self.statusKey) return;
    if (self.statusImageKey && [self.statusImageKey isEqualToString:self.statusKey] && self.statusItem.button.image) return;
    self.statusItem.button.image = [self templateImageForKey:self.statusKey];
    self.statusImageKey = self.statusKey;
}
// The brand library ships one template PNG per state and per scale: 18px for
// 1x displays and 36px for 2x (Retina). Every frame is pure black plus an
// alpha channel, so template=YES lets macOS recolour it for light and dark
// menu bars instead of baking a colour into the icon.
- (NSImage *)templateImageForKey:(NSString *)key {
    NSBundle *bundle = [NSBundle mainBundle];
    NSString *oneX = [bundle pathForResource:[key stringByAppendingString:@"-18"] ofType:@"png" inDirectory:@"PlugScribeTray"];
    NSString *twoX = [bundle pathForResource:[key stringByAppendingString:@"-36"] ofType:@"png" inDirectory:@"PlugScribeTray"];
    NSMutableArray<NSBitmapImageRep *> *reps = [NSMutableArray array];
    if (oneX) {
        NSData *data = [NSData dataWithContentsOfFile:oneX];
        NSBitmapImageRep *rep = data ? [[NSBitmapImageRep alloc] initWithData:data] : nil;
        if (rep) { [rep setSize:NSMakeSize(18, 18)]; [reps addObject:rep]; }
    }
    if (twoX) {
        NSData *data = [NSData dataWithContentsOfFile:twoX];
        NSBitmapImageRep *rep = data ? [[NSBitmapImageRep alloc] initWithData:data] : nil;
        if (rep) { [rep setSize:NSMakeSize(18, 18)]; [reps addObject:rep]; }
    }
    if (reps.count > 0) {
        NSImage *image = [[NSImage alloc] initWithSize:NSMakeSize(18, 18)];
        for (NSBitmapImageRep *rep in reps) [image addRepresentation:rep];
        [image setTemplate:YES];
        return image;
    }
    NSString *fallbackPath = [bundle pathForResource:@"PlugScribeMenu" ofType:@"png"];
    if (fallbackPath) {
        NSImage *fallback = [[NSImage alloc] initWithContentsOfFile:fallbackPath];
        if (fallback) {
            [fallback setSize:NSMakeSize(18, 18)];
            [fallback setTemplate:YES];
            return fallback;
        }
    }
    NSImage *symbol = [NSImage imageWithSystemSymbolName:@"waveform" accessibilityDescription:@"PlugScribe"];
    [symbol setTemplate:YES];
    return symbol;
}
- (void)applyMenuLanguage {
    self.menuLanguage = [self uiLanguage] ?: @"zh-CN";
    NSMenu *app = [[NSMenu alloc] initWithTitle:@"PlugScribe"];
    [app addItemWithTitle:[self localized:@"打开录音库" english:@"Open Library"] action:@selector(showWindow:) keyEquivalent:@"o"].target = self;
    [app addItem:[NSMenuItem separatorItem]];
    [app addItemWithTitle:[self localized:@"退出 PlugScribe" english:@"Quit PlugScribe"] action:@selector(requestQuit:) keyEquivalent:@"q"].target = self;
    NSMenuItem *root = [[NSMenuItem alloc] initWithTitle:@"PlugScribe" action:nil keyEquivalent:@""];
    root.submenu = app;
    NSMenu *main = [[NSMenu alloc] initWithTitle:@"PlugScribe"];
    [main addItem:root];
    // WKWebView relies on the responder chain for standard text commands.
    // Without an Edit menu macOS does not route common key equivalents such
    // as Command-V and Command-A into password and text fields.
    NSMenu *edit = [[NSMenu alloc] initWithTitle:[self localized:@"编辑" english:@"Edit"]];
    [edit addItemWithTitle:[self localized:@"撤销" english:@"Undo"] action:@selector(undo:) keyEquivalent:@"z"];
    NSMenuItem *redo = [edit addItemWithTitle:[self localized:@"重做" english:@"Redo"] action:@selector(redo:) keyEquivalent:@"Z"];
    redo.keyEquivalentModifierMask = NSEventModifierFlagCommand | NSEventModifierFlagShift;
    [edit addItem:[NSMenuItem separatorItem]];
    [edit addItemWithTitle:[self localized:@"剪切" english:@"Cut"] action:@selector(cut:) keyEquivalent:@"x"];
    [edit addItemWithTitle:[self localized:@"复制" english:@"Copy"] action:@selector(copy:) keyEquivalent:@"c"];
    [edit addItemWithTitle:[self localized:@"粘贴" english:@"Paste"] action:@selector(paste:) keyEquivalent:@"v"];
    [edit addItemWithTitle:[self localized:@"全选" english:@"Select All"] action:@selector(selectAll:) keyEquivalent:@"a"];
    NSMenuItem *editRoot = [[NSMenuItem alloc] initWithTitle:[self localized:@"编辑" english:@"Edit"] action:nil keyEquivalent:@""];
    editRoot.submenu = edit;
    [main addItem:editRoot];
    NSApp.mainMenu = main;
    NSMenu *status = [[NSMenu alloc] initWithTitle:@"PlugScribe"];
    [status addItemWithTitle:[self localized:@"打开录音库" english:@"Open Library"] action:@selector(showWindow:) keyEquivalent:@""].target = self;
    self.statusLine = [status addItemWithTitle:[self statusTextForKey:self.statusKey] action:nil keyEquivalent:@""];
    self.statusLine.enabled = NO;
    [status addItem:[NSMenuItem separatorItem]];
    [status addItemWithTitle:[self localized:@"退出 PlugScribe" english:@"Quit PlugScribe"] action:@selector(requestQuit:) keyEquivalent:@""].target = self;
    self.statusItem.menu = status;
}
- (void)buildMenus {
    self.statusItem = [[NSStatusBar systemStatusBar] statusItemWithLength:NSVariableStatusItemLength];
    [self applyStatusKey:self.statusKey ?: @"starting"];
    [self applyMenuLanguage];
}
- (void)startLanguageWatch {
    __weak PlugScribeDelegate *weakSelf = self;
    self.languageTimer = [NSTimer scheduledTimerWithTimeInterval:1.0 repeats:YES block:^(NSTimer *timer) {
        (void)timer;
        PlugScribeDelegate *strongSelf = weakSelf;
        if (!strongSelf || strongSelf.quitting) return;
        NSString *language = [strongSelf uiLanguage];
        if (!language || [language isEqualToString:strongSelf.menuLanguage]) return;
        [strongSelf applyMenuLanguage];
    }];
}
- (void)applicationDidFinishLaunching:(NSNotification *)notification {
    (void)notification;
    [self buildMenus];
    [self startLanguageWatch];
    self.window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0, 0, 1180, 780)
        styleMask:(NSWindowStyleMaskTitled|NSWindowStyleMaskClosable|NSWindowStyleMaskMiniaturizable|NSWindowStyleMaskResizable)
        backing:NSBackingStoreBuffered defer:NO];
    self.window.title = @"PlugScribe";
    self.window.delegate = self;
    self.webView = [[WKWebView alloc] initWithFrame:self.window.contentView.bounds];
    self.webView.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
    self.webView.navigationDelegate = self;
    [self.window.contentView addSubview:self.webView];
    [self.window center];
    [self showWindow:nil];
    [self waitForBackend];
}
- (void)waitForBackend {
    if (self.quitting) return;
    if (!self.task.isRunning && self.startupAttempts >= 4) { [self showStartupFailure:[self localized:@"本地服务未启动。请确认旧版没有运行，并检查 PlugScribe 日志。" english:@"The local service did not start. Make sure an older copy is not running, then check the PlugScribe log."]]; return; }
    NSURL *url = [NSURL URLWithString:@"http://127.0.0.1:8765/api/runtime"];
    [[[NSURLSession sharedSession] dataTaskWithURL:url completionHandler:^(NSData *data, NSURLResponse *response, NSError *error) {
        (void)data;
        NSHTTPURLResponse *http = (NSHTTPURLResponse *)response;
        dispatch_async(dispatch_get_main_queue(), ^{
            if (self.quitting) return;
            if (!error && http.statusCode == 200) {
                self.restartAttempts = 0;
                [self.webView loadRequest:[NSURLRequest requestWithURL:[NSURL URLWithString:@"http://127.0.0.1:8765/"]]];
                [self pollStatus];
            } else if (++self.startupAttempts >= 60) {
                [self showStartupFailure:[self localized:@"本地服务启动超时。请检查 PlugScribe 日志后重新打开。" english:@"The local service timed out. Check the PlugScribe log and reopen the app."]];
            } else {
                dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(0.5*NSEC_PER_SEC)), dispatch_get_main_queue(), ^{ [self waitForBackend]; });
            }
        });
    }] resume];
}
- (void)showStartupFailure:(NSString *)detail {
    [self applyStatusKey:@"startup_failed"];
    NSAlert *alert = [[NSAlert alloc] init];
    alert.messageText = [self localized:@"PlugScribe 无法启动" english:@"PlugScribe could not start"];
    alert.informativeText = detail;
    [alert runModal];
}
- (void)pollStatus {
    if (self.quitting || !self.task.isRunning) return;
    NSURL *url = [NSURL URLWithString:@"http://127.0.0.1:8765/api/status"];
    [[[NSURLSession sharedSession] dataTaskWithURL:url completionHandler:^(NSData *data, NSURLResponse *response, NSError *error) {
        NSHTTPURLResponse *http = (NSHTTPURLResponse *)response;
        BOOL active = NO;
        if (!error && http.statusCode == 200 && data) {
            NSDictionary *body = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
            NSDictionary *summary = [body isKindOfClass:[NSDictionary class]] ? body[@"summary"] : nil;
            active = [summary isKindOfClass:[NSDictionary class]] && [summary[@"active"] respondsToSelector:@selector(integerValue)] && [summary[@"active"] integerValue] > 0;
        }
        dispatch_async(dispatch_get_main_queue(), ^{
            if (self.quitting) return;
            self.activeWork = active;
            [self applyStatusKey:!self.task.isRunning ? @"stopped" : error ? @"disconnected" : active ? @"processing" : @"idle"];
            dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(2*NSEC_PER_SEC)), dispatch_get_main_queue(), ^{ [self pollStatus]; });
        });
    }] resume];
}
- (void)showWindow:(id)sender { (void)sender; [self.window makeKeyAndOrderFront:nil]; [NSApp activateIgnoringOtherApps:YES]; }
- (BOOL)windowShouldClose:(NSWindow *)window { [window orderOut:nil]; return NO; }
- (BOOL)applicationShouldHandleReopen:(NSApplication *)application hasVisibleWindows:(BOOL)visible {
    (void)application; (void)visible; [self showWindow:nil]; return YES;
}
- (BOOL)hasActiveWorkNow {
    __block NSNumber *active = nil;
    dispatch_semaphore_t done = dispatch_semaphore_create(0);
    NSURL *url = [NSURL URLWithString:@"http://127.0.0.1:8765/api/status"];
    [[[NSURLSession sharedSession] dataTaskWithURL:url completionHandler:^(NSData *data, NSURLResponse *response, NSError *error) {
        if (!error && [(NSHTTPURLResponse *)response statusCode] == 200 && data) {
            NSDictionary *body = [NSJSONSerialization JSONObjectWithData:data options:0 error:nil];
            NSDictionary *summary = [body isKindOfClass:[NSDictionary class]] ? body[@"summary"] : nil;
            if ([summary isKindOfClass:[NSDictionary class]]) active = summary[@"active"];
        }
        dispatch_semaphore_signal(done);
    }] resume];
    if (dispatch_semaphore_wait(done, dispatch_time(DISPATCH_TIME_NOW, (int64_t)(1.5*NSEC_PER_SEC))) != 0) return self.activeWork;
    return [active respondsToSelector:@selector(integerValue)] ? active.integerValue > 0 : self.activeWork;
}
- (void)requestQuit:(id)sender {
    (void)sender;
    if (self.quitting) return;
    if ([self hasActiveWorkNow]) {
        NSAlert *alert = [[NSAlert alloc] init];
        alert.messageText = [self localized:@"还有录音正在处理" english:@"A recording is still processing"];
        alert.informativeText = [self localized:@"停止并退出会尽快结束当前处理。已完整复制的录音仍留在本机；下次打开时，这条录音可能需要重新转录。" english:@"Stopping and quitting ends the current processing as soon as possible. Recordings that were fully copied stay on this Mac; this recording may need to be transcribed again next time."];
        [alert addButtonWithTitle:[self localized:@"停止并退出" english:@"Stop and Quit"]];
        [alert addButtonWithTitle:[self localized:@"继续后台运行" english:@"Keep Running in Background"]];
        [alert addButtonWithTitle:[self localized:@"取消" english:@"Cancel"]];
        NSModalResponse answer = [alert runModal];
        if (answer == NSAlertSecondButtonReturn) { [self.window orderOut:nil]; return; }
        if (answer != NSAlertFirstButtonReturn) return;
    }
    self.quitting = YES;
    [self applyStatusKey:@"quitting"];
    if (!self.task.isRunning) { self.quitApproved = YES; [NSApp terminate:nil]; return; }
    [self.task terminate];
}

// The backend task owns only the local service. The shell decides what its exit
// means: a requested quit ends the app, a pending in-place update ends the app so
// the helper can swap the bundle, an explicit user exit ends the app too, and
// anything else is a crash we retry.
- (void)backendExited {
    if (self.quitting) { self.quitApproved = YES; [NSApp terminate:nil]; return; }
    if (self.pendingSwapMarker && [[NSFileManager defaultManager] fileExistsAtPath:self.pendingSwapMarker]) {
        self.quitApproved = YES;
        [NSApp terminate:nil];
        return;
    }
    if (self.userExitMarker && [[NSFileManager defaultManager] fileExistsAtPath:self.userExitMarker]) {
        [[NSFileManager defaultManager] removeItemAtPath:self.userExitMarker error:nil];
        self.quitApproved = YES;
        [NSApp terminate:nil];
        return;
    }
    if (self.restartAttempts >= 5) {
        [self applyStatusKey:@"gave_up"];
        return;
    }
    self.restartAttempts += 1;
    NSTimeInterval delay = MIN(2.0 * (NSTimeInterval)self.restartAttempts, 10.0);
    [self applyStatusKey:@"restarting"];
    __weak PlugScribeDelegate *weakSelf = self;
    dispatch_after(dispatch_time(DISPATCH_TIME_NOW, (int64_t)(delay * NSEC_PER_SEC)), dispatch_get_main_queue(), ^{
        PlugScribeDelegate *strongSelf = weakSelf;
        if (strongSelf && !strongSelf.quitting) [strongSelf startBackend];
    });
}

- (BOOL)startBackend {
    self.startupAttempts = 0;
    self.activeWork = NO;
    NSTask *task = [NSTask new];
    task.launchPath = self.pythonPath;
    task.arguments = @[@"-m",@"plugscribe",@"app",@"--config",[self.supportDir stringByAppendingPathComponent:@"config.json"]];
    task.currentDirectoryPath = self.appRoot;
    task.standardOutput = self.logHandle;
    task.standardError = self.logHandle;
    NSString *runtime = self.runtimeDir;
    task.environment = @{@"PYTHONNOUSERSITE":@"1",@"PYTHONDONTWRITEBYTECODE":@"1",@"PYTHONPATH":self.appRoot,
        @"PLUGSCRIBE_APP_SUPPORT":self.supportDir,
        @"PLUGSCRIBE_LOG_DIR":self.logDir,
        @"PLUGSCRIBE_CACHE_DIR":self.cacheDir,
        @"TMPDIR":self.cacheDir,
        @"PATH":[NSString stringWithFormat:@"%@:/usr/bin:/bin", runtime]};
    __weak PlugScribeDelegate *weakSelf = self;
    task.terminationHandler = ^(NSTask *finished) {
        (void)finished;
        dispatch_async(dispatch_get_main_queue(), ^{ [weakSelf backendExited]; });
    };
    NSError *error = nil;
    if (![task launchAndReturnError:&error]) {
        self.lastLaunchError = error.localizedDescription;
        return NO;
    }
    self.task = task;
    [self applyStatusKey:@"starting"];
    [self waitForBackend];
    return YES;
}
- (NSApplicationTerminateReply)applicationShouldTerminate:(NSApplication *)application {
    (void)application;
    if (self.quitApproved) return NSTerminateNow;
    [self requestQuit:nil];
    return NSTerminateCancel;
}
- (void)applicationWillTerminate:(NSNotification *)notification {
    (void)notification;
    [self.languageTimer invalidate];
    if (self.task.isRunning) [self.task terminate];
}
- (void)webView:(WKWebView *)view decidePolicyForNavigationAction:(WKNavigationAction *)action decisionHandler:(void (^)(WKNavigationActionPolicy))decision {
    (void)view;
    NSURL *url = action.request.URL;
    BOOL local = [url.scheme isEqualToString:@"http"] && [url.host isEqualToString:@"127.0.0.1"] && url.port.integerValue == 8765;
    if (local) { decision(WKNavigationActionPolicyAllow); return; }
    if (action.navigationType == WKNavigationTypeLinkActivated && [@[@"https",@"http"] containsObject:url.scheme]) [[NSWorkspace sharedWorkspace] openURL:url];
    decision(WKNavigationActionPolicyCancel);
}
@end

int main(int argc, const char **argv) {
    (void)argc; (void)argv;
    @autoreleasepool {
        NSString *root = [[[NSBundle mainBundle] resourcePath] stringByAppendingPathComponent:@"app"];
        NSString *runtime = [[[NSBundle mainBundle] resourcePath] stringByAppendingPathComponent:@"local-runtime"];
        NSString *pythonVersion = [[NSBundle mainBundle] objectForInfoDictionaryKey:@"PlugScribePythonVersion"] ?: @"3.14";
        NSString *python = [[[NSBundle mainBundle] bundlePath] stringByAppendingPathComponent:[NSString stringWithFormat:@"Contents/Frameworks/Python.framework/Versions/%@/bin/python3", pythonVersion]];
        NSString *home = NSHomeDirectory();
        NSString *support = [home stringByAppendingPathComponent:@"Library/Application Support/PlugScribe"];
        NSString *logs = [home stringByAppendingPathComponent:@"Library/Logs/PlugScribe"];
        NSString *cache = [home stringByAppendingPathComponent:@"Library/Caches/PlugScribe"];
        NSFileManager *files = [NSFileManager defaultManager];
        [files createDirectoryAtPath:support withIntermediateDirectories:YES attributes:@{NSFilePosixPermissions:@0700} error:nil];
        [files createDirectoryAtPath:logs withIntermediateDirectories:YES attributes:@{NSFilePosixPermissions:@0700} error:nil];
        [files createDirectoryAtPath:cache withIntermediateDirectories:YES attributes:@{NSFilePosixPermissions:@0700} error:nil];
        NSString *logPath = [logs stringByAppendingPathComponent:@"app.log"];
        if (![files fileExistsAtPath:logPath]) [files createFileAtPath:logPath contents:nil attributes:@{NSFilePosixPermissions:@0600}];
        NSFileHandle *log = [NSFileHandle fileHandleForWritingAtPath:logPath];
        [log seekToEndOfFile];
        NSApplication *application = [NSApplication sharedApplication];
        PlugScribeDelegate *delegate = [PlugScribeDelegate new];
        application.delegate = delegate;
        [application setActivationPolicy:NSApplicationActivationPolicyRegular];
        delegate.pythonPath = python;
        delegate.appRoot = root;
        delegate.runtimeDir = runtime;
        delegate.supportDir = support;
        delegate.logDir = logs;
        delegate.cacheDir = cache;
        delegate.logHandle = log;
        delegate.pendingSwapMarker = [support stringByAppendingPathComponent:@"updates/pending-swap.json"];
        delegate.userExitMarker = [support stringByAppendingPathComponent:@"user-exit.json"];
        if (![delegate startBackend]) {
            NSAlert *alert = [[NSAlert alloc] init];
            alert.messageText = [delegate localized:@"PlugScribe 无法启动" english:@"PlugScribe could not start"];
            alert.informativeText = delegate.lastLaunchError ?: [delegate localized:@"无法启动本地服务" english:@"Could not start the local service"];
            [alert runModal];
            return 1;
        }
        [application run];
    }
    return 0;
}
