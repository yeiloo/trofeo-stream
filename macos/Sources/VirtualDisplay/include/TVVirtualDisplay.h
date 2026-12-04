#import <CoreGraphics/CoreGraphics.h>
#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

/// A WindowServer virtual display that lives as long as this object.
@interface TVVirtualDisplay : NSObject
@property(nonatomic, readonly) CGDirectDisplayID displayID;
- (nullable instancetype)initWithWidth:(unsigned int)width
                                height:(unsigned int)height
                                  name:(NSString *)name
                                 error:(NSError **)error NS_DESIGNATED_INITIALIZER;
- (instancetype)init NS_UNAVAILABLE;
/// Removes the display. Also happens on dealloc.
- (void)invalidate;
@end

NS_ASSUME_NONNULL_END
