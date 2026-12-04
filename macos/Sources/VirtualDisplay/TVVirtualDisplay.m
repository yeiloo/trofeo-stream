#import "TVVirtualDisplay.h"
#import <AppKit/AppKit.h>
#include <dlfcn.h>

@protocol TVDescriptor
@property unsigned int vendorID, productID, serialNum, serialNumber, maxPixelsWide, maxPixelsHigh;
@property CGSize sizeInMillimeters;
@property CGPoint whitePoint, redPrimary, greenPrimary, bluePrimary;
@property (strong) dispatch_queue_t queue;
@property (copy) NSString *name;
@end

@protocol TVSettings
@property unsigned int hiDPI, rotation;
@property (copy) NSArray *modes;
@end

@protocol TVDisplay
@property (readonly) unsigned int displayID;
- (instancetype)initWithDescriptor:(id)descriptor;
- (BOOL)applySettings:(id)settings;
@end

@protocol TVMode
- (instancetype)initWithWidth:(unsigned int)width height:(unsigned int)height refreshRate:(double)refresh;
@end

static NSError *TVError(NSString *message) {
    return [NSError errorWithDomain:@"TrofeoVirtualDisplay" code:1
                           userInfo:@{NSLocalizedDescriptionKey : message}];
}

/// Make sure the new display extends the desktop rather than mirroring.
static void TVExtend(CGDirectDisplayID display) {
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

@implementation TVVirtualDisplay {
    id _display;
}

- (instancetype)initWithWidth:(unsigned int)width
                       height:(unsigned int)height
                         name:(NSString *)name
                        error:(NSError **)error {
    self = [super init];
    if (!self)
        return nil;
    Class descriptorType = NSClassFromString(@"CGVirtualDisplayDescriptor");
    Class displayType = NSClassFromString(@"CGVirtualDisplay");
    Class modeType = NSClassFromString(@"CGVirtualDisplayMode");
    Class settingsType = NSClassFromString(@"CGVirtualDisplaySettings");
    if (!descriptorType || !displayType || !modeType || !settingsType) {
        if (error)
            *error = TVError(@"WindowServer virtual display API is unavailable.");
        return nil;
    }
    id<TVDescriptor> descriptor = [[descriptorType alloc] init];
    descriptor.vendorID = 0x5452;
    descriptor.productID = 0x0916;
    descriptor.serialNum = (unsigned int)getpid();
    if ([(id)descriptor respondsToSelector:@selector(setSerialNumber:)])
        descriptor.serialNumber = descriptor.serialNum;
    descriptor.queue = dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0);
    descriptor.name = name;
    const double ppi = 100;
    descriptor.sizeInMillimeters = CGSizeMake(25.4 * width / ppi, 25.4 * height / ppi);
    descriptor.maxPixelsWide = width;
    descriptor.maxPixelsHigh = height;
    descriptor.whitePoint = CGPointMake(0.3127, 0.3290);
    descriptor.redPrimary = CGPointMake(0.6400, 0.3300);
    descriptor.greenPrimary = CGPointMake(0.3000, 0.6000);
    descriptor.bluePrimary = CGPointMake(0.1500, 0.0600);

    id<TVDisplay> display = [(id<TVDisplay>)[displayType alloc] initWithDescriptor:descriptor];
    id<TVSettings> settings = [[settingsType alloc] init];
    id mode = [(id<TVMode>)[modeType alloc] initWithWidth:width height:height refreshRate:60.0];
    if (!display || !settings || !mode) {
        if (error)
            *error = TVError(@"Cannot allocate a macOS virtual display.");
        return nil;
    }
    settings.hiDPI = 0;
    settings.rotation = 0;
    settings.modes = @[ mode ];
    if (![display applySettings:settings] || display.displayID == 0) {
        if (error)
            *error = TVError(@"WindowServer rejected the virtual display mode.");
        return nil;
    }
    _display = display;
    _displayID = display.displayID;
    TVExtend(_displayID);
    return self;
}

- (void)invalidate {
    _display = nil;
}

- (void)dealloc {
    _display = nil;
}

@end
