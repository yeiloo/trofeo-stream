/* WindowServer display lifetime and ScreenCaptureKit bridge. */
#import <AppKit/AppKit.h>
#import <CoreGraphics/CoreGraphics.h>
#import <ScreenCaptureKit/ScreenCaptureKit.h>
#include <dlfcn.h>

/* Private CoreGraphics classes are looked up at runtime. */
@protocol VirtualDescriptor
@property unsigned int vendorID, productID, serialNum, serialNumber, maxPixelsWide, maxPixelsHigh;
@property CGSize sizeInMillimeters;
@property CGPoint whitePoint, redPrimary, greenPrimary, bluePrimary;
@property (strong) dispatch_queue_t queue;
@property (copy) NSString *name;
@end

@protocol VirtualSettings
@property unsigned int hiDPI, rotation;
@property (copy) NSArray *modes;
@end

@protocol VirtualDisplay
@property (readonly) unsigned int displayID;
- (instancetype)initWithDescriptor:(id)descriptor;
- (BOOL)applySettings:(id)settings;
@end

@protocol VirtualMode
- (instancetype)initWithWidth:(unsigned int)width height:(unsigned int)height refreshRate:(double)refresh;
@end

static int fail(NSString *message) {
    fprintf(stderr, "%s\n", message.UTF8String);
    return 1;
}


static int list_displays(void) {
    CGDirectDisplayID displays[64];
    uint32_t count = 0;
    if (CGGetActiveDisplayList(64, displays, &count) != kCGErrorSuccess)
        return fail(@"Cannot enumerate desktop displays.");
    for (uint32_t i = 0; i < count; i++) {
        CGDirectDisplayID display = displays[i];
        CGRect bounds = CGDisplayBounds(display);
        printf("%u %d %d %d %d %d\n", display, (int)bounds.origin.x, (int)bounds.origin.y,
               (int)bounds.size.width, (int)bounds.size.height, CGDisplayIsMain(display) != 0);
    }
    return 0;
}

static void extend_display(CGDirectDisplayID display) {
    if (CGDisplayIsActive(display) && !CGDisplayIsInMirrorSet(display))
        return;

    CGDisplayConfigRef config;
    if (CGBeginDisplayConfiguration(&config) != kCGErrorSuccess)
        return;
    if (!CGDisplayIsActive(display)) {
        typedef CGError (*EnableDisplay)(CGDisplayConfigRef, CGDirectDisplayID, bool);
        EnableDisplay enable = (EnableDisplay)dlsym(RTLD_DEFAULT, "CGSConfigureDisplayEnabled");
        if (enable && enable(config, display, true) != kCGErrorSuccess) {
            CGCancelDisplayConfiguration(config);
            return;
        }
    }
    if (CGConfigureDisplayMirrorOfDisplay(config, display, kCGNullDirectDisplay) == kCGErrorSuccess)
        CGCompleteDisplayConfiguration(config, kCGConfigureForSession);
    else
        CGCancelDisplayConfiguration(config);
}

static int virtual_display(unsigned int width, unsigned int height) {
    Class descriptor_type = NSClassFromString(@"CGVirtualDisplayDescriptor");
    Class display_type = NSClassFromString(@"CGVirtualDisplay");
    Class mode_type = NSClassFromString(@"CGVirtualDisplayMode");
    Class settings_type = NSClassFromString(@"CGVirtualDisplaySettings");
    if (!descriptor_type || !display_type || !mode_type || !settings_type)
        return fail(@"WindowServer virtual display API is unavailable.");
    id<VirtualDescriptor> descriptor = [[descriptor_type alloc] init];
    descriptor.vendorID = 0x5452;
    descriptor.productID = 0x0916;
    descriptor.serialNum = (unsigned int)getpid();
    if ([(id)descriptor respondsToSelector:@selector(setSerialNumber:)])
        descriptor.serialNumber = descriptor.serialNum;
    descriptor.queue = dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0);
    descriptor.name = @"Trofeo Stream";
    const double nominal_ppi = 100;
    descriptor.sizeInMillimeters = CGSizeMake(25.4 * width / nominal_ppi, 25.4 * height / nominal_ppi);
    descriptor.maxPixelsWide = width;
    descriptor.maxPixelsHigh = height;
    descriptor.whitePoint = CGPointMake(0.3127, 0.3290);
    descriptor.redPrimary = CGPointMake(0.6400, 0.3300);
    descriptor.greenPrimary = CGPointMake(0.3000, 0.6000);
    descriptor.bluePrimary = CGPointMake(0.1500, 0.0600);

    __attribute__((objc_precise_lifetime)) id<VirtualDisplay> display =
        [(id<VirtualDisplay>)[display_type alloc] initWithDescriptor:descriptor];
    id<VirtualSettings> settings = [[settings_type alloc] init];
    id mode = [(id<VirtualMode>)[mode_type alloc] initWithWidth:width height:height refreshRate:60.0];
    if (!display || !settings || !mode)
        return fail(@"Cannot allocate a macOS virtual display.");
    settings.hiDPI = 0;
    settings.rotation = 0;
    settings.modes = @[mode];
    if (![display applySettings:settings] || display.displayID == 0)
        return fail(@"WindowServer rejected the virtual display mode.");
    extend_display(display.displayID);
    printf("%u\n", display.displayID);
    fflush(stdout);
    while (getchar() != EOF) {
    }
    return 0;
}

static BOOL await_capture(dispatch_semaphore_t ready) {
    return dispatch_semaphore_wait(ready, dispatch_time(DISPATCH_TIME_NOW, 8 * NSEC_PER_SEC)) == 0;
}

static int capture(CGDirectDisplayID id_to_capture, CGRect crop) {
    if (!CGPreflightScreenCaptureAccess())
        return fail(@"Enable Screen & System Audio Recording for your terminal, then reopen it.");
    dispatch_semaphore_t content_ready = dispatch_semaphore_create(0);
    __block NSError *content_error = nil;
    __block SCDisplay *display = nil;
    [SCShareableContent getShareableContentExcludingDesktopWindows:NO
                                              onScreenWindowsOnly:YES
                                                 completionHandler:^(SCShareableContent *content, NSError *error) {
        content_error = error;
        for (SCDisplay *candidate in content.displays) {
            if (candidate.displayID == id_to_capture) {
                display = candidate;
                break;
            }
        }
        dispatch_semaphore_signal(content_ready);
    }];
    if (!await_capture(content_ready))
        return fail(@"ScreenCaptureKit timed out enumerating displays.");
    if (!display)
        return fail(content_error.localizedDescription ?: @"ScreenCaptureKit could not find the requested display.");

    SCContentFilter *filter = [[SCContentFilter alloc] initWithDisplay:display excludingWindows:@[]];
    SCStreamConfiguration *config = [[SCStreamConfiguration alloc] init];
    config.sourceRect = crop;
    config.width = (size_t)crop.size.width;
    config.height = (size_t)crop.size.height;
    config.showsCursor = YES;
    config.colorSpaceName = kCGColorSpaceSRGB;

    size_t stride = config.width * 4;
    CGColorSpaceRef space = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    CGContextRef bitmap = CGBitmapContextCreate(NULL, config.width, config.height, 8, stride, space,
                                                kCGBitmapByteOrder32Big | kCGImageAlphaNoneSkipLast);
    CGColorSpaceRelease(space);
    if (!bitmap)
        return fail(@"Cannot allocate the screen capture buffer.");

    int status = 0;
    while (getchar() != EOF) {
        @autoreleasepool {
            dispatch_semaphore_t image_ready = dispatch_semaphore_create(0);
            __block CGImageRef image = NULL;
            __block NSError *capture_error = nil;
            [SCScreenshotManager captureImageWithFilter:filter configuration:config
                                     completionHandler:^(CGImageRef frame, NSError *error) {
                capture_error = error;
                if (frame)
                    image = CGImageRetain(frame);
                dispatch_semaphore_signal(image_ready);
            }];
            if (!await_capture(image_ready)) {
                status = fail(@"ScreenCaptureKit timed out waiting for a frame.");
                break;
            }
            if (!image) {
                status = fail(capture_error.localizedDescription ?: @"ScreenCaptureKit returned no frame.");
                break;
            }
            CGContextDrawImage(bitmap, CGRectMake(0, 0, config.width, config.height), image);
            CGImageRelease(image);
            if (fwrite(CGBitmapContextGetData(bitmap), stride, config.height, stdout) != config.height ||
                fflush(stdout) == EOF) {
                status = fail(@"The capture pipe closed.");
                break;
            }
        }
    }
    CGContextRelease(bitmap);
    return status;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        if (argc == 2 && strcmp(argv[1], "list") == 0)
            return list_displays();
        if (argc == 2 && strcmp(argv[1], "permission") == 0)
            return CGRequestScreenCaptureAccess() ? 0 : fail(@"Allow screen recording and reopen your terminal.");
        if (argc == 4 && strcmp(argv[1], "virtual") == 0)
            return virtual_display((unsigned int)atoi(argv[2]), (unsigned int)atoi(argv[3]));
        if (argc == 7 && strcmp(argv[1], "capture") == 0 && atoi(argv[5]) > 0 && atoi(argv[6]) > 0)
            return capture((CGDirectDisplayID)strtoul(argv[2], NULL, 10),
                           CGRectMake(atoi(argv[3]), atoi(argv[4]), atoi(argv[5]), atoi(argv[6])));
        return fail(@"Invalid Trofeo macOS helper command.");
    }
}
