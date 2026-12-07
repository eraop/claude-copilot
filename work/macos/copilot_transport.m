#import <Foundation/Foundation.h>
#import <dispatch/dispatch.h>
#include <signal.h>
#include <stdio.h>
#include <unistd.h>

static const NSUInteger maxMetadata = 64 * 1024;
static const NSUInteger maxRequest = 34 * 1024 * 1024;

static BOOL writeBytes(NSData *data)
{
    return fwrite(data.bytes, 1, data.length, stdout) == data.length && fflush(stdout) == 0;
}

static BOOL writeMetadata(NSDictionary *metadata)
{
    NSData *data = [NSJSONSerialization dataWithJSONObject:metadata options:0 error:NULL];
    return data && fwrite(data.bytes, 1, data.length, stdout) == data.length
        && fputc('\n', stdout) != EOF && fflush(stdout) == 0;
}

static NSMutableURLRequest *readRequest(void)
{
    NSMutableData *line = [NSMutableData data];
    int character;
    while ((character = fgetc(stdin)) != '\n') {
        if (character == EOF || line.length >= maxMetadata) {
            return nil;
        }
        unsigned char byte = (unsigned char)character;
        [line appendBytes:&byte length:1];
    }

    id json = [NSJSONSerialization JSONObjectWithData:line options:0 error:NULL];
    if (![json isKindOfClass:NSDictionary.class] || [json count] != 3) {
        return nil;
    }
    NSString *method = json[@"method"];
    NSString *path = json[@"path"];
    NSDictionary *headers = json[@"headers"];
    if (![method isKindOfClass:NSString.class] || ![path isKindOfClass:NSString.class]
        || ![headers isKindOfClass:NSDictionary.class]) {
        return nil;
    }
    BOOL isGet = [method isEqualToString:@"GET"];
    BOOL isPing = [path isEqualToString:@"/_ping"];
    BOOL validRoute = (isGet && ([path isEqualToString:@"/models"] || isPing))
        || ([method isEqualToString:@"POST"] && ([path isEqualToString:@"/v1/messages"]
            || [path isEqualToString:@"/v1/messages/count_tokens"]));
    if (!validRoute) {
        return nil;
    }

    NSURL *url = [NSURL URLWithString:[@"https://api.githubcopilot.com" stringByAppendingString:path]];
    NSMutableURLRequest *request = [NSMutableURLRequest requestWithURL:url
        cachePolicy:NSURLRequestReloadIgnoringLocalCacheData timeoutInterval:isPing ? 15 : 180];
    request.HTTPMethod = method;
    request.HTTPShouldHandleCookies = NO;
    NSSet *allowed = [NSSet setWithArray:@[
        @"accept", @"accept-encoding", @"anthropic-beta", @"anthropic-version", @"authorization",
        @"content-type", @"copilot-integration-id", @"user-agent", @"x-github-api-version",
        @"x-interaction-id", @"x-request-id",
    ]];
    NSMutableSet *seen = [NSMutableSet set];
    for (NSString *name in headers) {
        NSString *value = headers[name];
        NSString *key = name.lowercaseString;
        if (![allowed containsObject:key] || [seen containsObject:key]
            || ![value isKindOfClass:NSString.class]
            || [value rangeOfCharacterFromSet:NSCharacterSet.controlCharacterSet].location != NSNotFound) {
            return nil;
        }
        [seen addObject:key];
        [request setValue:value forHTTPHeaderField:name];
    }

    NSMutableData *body = [NSMutableData data];
    unsigned char chunk[16 * 1024];
    size_t count;
    while ((count = fread(chunk, 1, sizeof(chunk), stdin)) != 0) {
        if (isGet || body.length + count > maxRequest - line.length - 1) {
            return nil;
        }
        [body appendBytes:chunk length:count];
    }
    if (ferror(stdin)) {
        return nil;
    }
    if (!isGet) {
        request.HTTPBody = body;
    }
    return request;
}

static NSArray *responseHeaders(NSHTTPURLResponse *response)
{
    NSSet *excluded = [NSSet setWithArray:@[
        @"authorization", @"connection", @"content-encoding", @"content-length", @"keep-alive",
        @"proxy-authenticate", @"proxy-authorization", @"set-cookie", @"trailer", @"transfer-encoding", @"upgrade",
    ]];
    NSMutableArray *result = [NSMutableArray array];
    NSDictionary *headers = response.allHeaderFields;
    for (NSString *name in headers) {
        if (![name isKindOfClass:NSString.class] || [excluded containsObject:name.lowercaseString]) {
            continue;
        }
        NSString *value = [headers[name] description];
        if ([value rangeOfCharacterFromSet:NSCharacterSet.newlineCharacterSet].location == NSNotFound) {
            [result addObject:@[name, value]];
        }
    }
    return result;
}

static NSString *errorCategory(NSError *error)
{
    if (![error.domain isEqualToString:NSURLErrorDomain]) {
        return @"network";
    }
    switch (error.code) {
        case NSURLErrorCannotFindHost:
        case NSURLErrorDNSLookupFailed:
            return @"dns";
        case NSURLErrorTimedOut:
            return @"timeout";
        case NSURLErrorSecureConnectionFailed:
        case NSURLErrorServerCertificateHasBadDate:
        case NSURLErrorServerCertificateUntrusted:
        case NSURLErrorServerCertificateHasUnknownRoot:
        case NSURLErrorServerCertificateNotYetValid:
        case NSURLErrorClientCertificateRejected:
        case NSURLErrorClientCertificateRequired:
        case NSURLErrorAppTransportSecurityRequiresSecureConnection:
            return @"tls";
        default:
            return @"network";
    }
}

@interface CopilotTransport : NSObject <NSURLSessionDataDelegate>
@property (nonatomic, strong) dispatch_semaphore_t finished;
@property (nonatomic) BOOL sentMetadata;
@property (nonatomic) BOOL failed;
@end

@implementation CopilotTransport
- (void)URLSession:(NSURLSession *)session task:(NSURLSessionTask *)task
    willPerformHTTPRedirection:(NSHTTPURLResponse *)response newRequest:(NSURLRequest *)request
    completionHandler:(void (^)(NSURLRequest *))completionHandler
{
    (void)session;
    (void)task;
    (void)response;
    (void)request;
    // Refuse redirects before URLSession can forward the bearer token.
    completionHandler(nil);
}

- (void)URLSession:(NSURLSession *)session dataTask:(NSURLSessionDataTask *)task
    didReceiveResponse:(NSURLResponse *)response
    completionHandler:(void (^)(NSURLSessionResponseDisposition))completionHandler
{
    (void)session;
    (void)task;
    if (![response isKindOfClass:NSHTTPURLResponse.class]) {
        completionHandler(NSURLSessionResponseCancel);
        return;
    }
    NSHTTPURLResponse *http = (NSHTTPURLResponse *)response;
    self.sentMetadata = writeMetadata(@{@"status": @(http.statusCode), @"headers": responseHeaders(http)});
    completionHandler(self.sentMetadata ? NSURLSessionResponseAllow : NSURLSessionResponseCancel);
}

- (void)URLSession:(NSURLSession *)session dataTask:(NSURLSessionDataTask *)task didReceiveData:(NSData *)data
{
    (void)session;
    if (!self.sentMetadata || !writeBytes(data)) {
        self.failed = YES;
        [task cancel];
    }
}

- (void)URLSession:(NSURLSession *)session task:(NSURLSessionTask *)task didCompleteWithError:(NSError *)error
{
    (void)session;
    (void)task;
    if (!self.sentMetadata) {
        writeMetadata(@{@"error": errorCategory(error), @"code": @(error.code)});
    }
    self.failed = self.failed || error != nil || !self.sentMetadata;
    dispatch_semaphore_signal(self.finished);
}
@end

int main(void)
{
    @autoreleasepool {
        pid_t parent = getppid();
        if (parent <= 1) {
            return 1;
        }
        signal(SIGPIPE, SIG_IGN);
        NSMutableURLRequest *request = readRequest();
        if (!request) {
            writeMetadata(@{@"error": @"network", @"code": @(-1)});
            return 1;
        }

        NSURLSessionConfiguration *configuration = NSURLSessionConfiguration.ephemeralSessionConfiguration;
        configuration.timeoutIntervalForRequest = request.timeoutInterval;
        configuration.timeoutIntervalForResource = 3600;
        configuration.waitsForConnectivity = NO;
        configuration.HTTPShouldSetCookies = NO;
        configuration.URLCache = nil;
        configuration.URLCredentialStorage = nil;

        CopilotTransport *delegate = [[CopilotTransport alloc] init];
        delegate.finished = dispatch_semaphore_create(0);
        NSOperationQueue *queue = [[NSOperationQueue alloc] init];
        queue.maxConcurrentOperationCount = 1;
        NSURLSession *session = [NSURLSession sessionWithConfiguration:configuration delegate:delegate delegateQueue:queue];
        NSURLSessionDataTask *task = [session dataTaskWithRequest:request];
        dispatch_source_t parentWatch = dispatch_source_create(DISPATCH_SOURCE_TYPE_PROC, parent,
            DISPATCH_PROC_EXIT, dispatch_get_global_queue(QOS_CLASS_UTILITY, 0));
        if (!parentWatch) {
            writeMetadata(@{@"error": @"network", @"code": @(-1)});
            return 1;
        }
        dispatch_source_set_event_handler(parentWatch, ^{ [task cancel]; });
        dispatch_activate(parentWatch);
        if (getppid() == parent) {
            [task resume];
        } else {
            [task cancel];
        }
        dispatch_semaphore_wait(delegate.finished, DISPATCH_TIME_FOREVER);
        dispatch_source_cancel(parentWatch);
        [session finishTasksAndInvalidate];
        return delegate.failed ? 1 : 0;
    }
}
