// DXGI Desktop Duplication bridge for Windows 10 / 11.
//
//   trofeo-win list
//   trofeo-win capture \\.\DISPLAY1 X Y W H
//
// "capture" crops a rectangle relative to the named output. Every byte read
// from stdin requests one frame, written to stdout as W*H*4 bytes of BGRX.
// When the desktop has not changed, the last frame is repeated. Exit code 3
// means duplication is unavailable for this output and the caller should fall
// back to GDI capture.
//
// MSVC:  cl /nologo /O2 /EHsc /std:c++17 windows.cpp /link d3d11.lib dxgi.lib /OUT:trofeo-win.exe
// MinGW: g++ -O2 -std=c++17 -municode -static windows.cpp -ld3d11 -ldxgi -o trofeo-win.exe

#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <d3d11.h>
#include <dxgi1_2.h>
#include <fcntl.h>
#include <io.h>
#include <wrl/client.h>

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cwchar>
#include <vector>

using Microsoft::WRL::ComPtr;

namespace {

constexpr int kUnavailable = 3;

int fail(const char *message, HRESULT hr = S_OK, int code = 1) {
    if (FAILED(hr))
        std::fprintf(stderr, "%s (HRESULT 0x%08lX)\n", message, static_cast<unsigned long>(hr));
    else
        std::fprintf(stderr, "%s\n", message);
    return code;
}

struct Output {
    ComPtr<IDXGIAdapter1> adapter;
    ComPtr<IDXGIOutput1> output;
    DXGI_OUTPUT_DESC desc{};
};

template <typename Visit>
HRESULT each_output(Visit visit) {
    ComPtr<IDXGIFactory1> factory;
    HRESULT hr = CreateDXGIFactory1(IID_PPV_ARGS(&factory));
    if (FAILED(hr))
        return hr;
    ComPtr<IDXGIAdapter1> adapter;
    for (UINT a = 0; factory->EnumAdapters1(a, &adapter) != DXGI_ERROR_NOT_FOUND; ++a) {
        ComPtr<IDXGIOutput> output;
        for (UINT o = 0; adapter->EnumOutputs(o, &output) != DXGI_ERROR_NOT_FOUND; ++o) {
            Output item;
            item.adapter = adapter;
            if (SUCCEEDED(output.As(&item.output)) && SUCCEEDED(output->GetDesc(&item.desc)) &&
                item.desc.AttachedToDesktop && visit(item))
                return S_OK;
        }
    }
    return S_FALSE;
}

int list_outputs() {
    HRESULT hr = each_output([](const Output &item) {
        const RECT &r = item.desc.DesktopCoordinates;
        std::wprintf(L"%ls %ld %ld %ld %ld %d\n", item.desc.DeviceName, r.left, r.top, r.right - r.left,
                     r.bottom - r.top, static_cast<int>(item.desc.Rotation));
        return false;
    });
    return FAILED(hr) ? fail("Cannot enumerate DXGI outputs.", hr) : 0;
}

class Duplicator {
  public:
    Duplicator(const wchar_t *name, D3D11_BOX box) : name_(name), box_(box) {}

    HRESULT open() {
        dup_.Reset();
        staging_.Reset();
        context_.Reset();
        device_.Reset();
        Output found;
        bool matched = false;
        HRESULT hr = each_output([&](const Output &item) {
            if (_wcsicmp(item.desc.DeviceName, name_) != 0)
                return false;
            found = item;
            matched = true;
            return true;
        });
        if (FAILED(hr))
            return hr;
        if (!matched)
            return DXGI_ERROR_NOT_FOUND;
        const RECT &r = found.desc.DesktopCoordinates;
        if (box_.right > static_cast<UINT>(r.right - r.left) || box_.bottom > static_cast<UINT>(r.bottom - r.top))
            return E_INVALIDARG;
        static const D3D_FEATURE_LEVEL levels[] = {D3D_FEATURE_LEVEL_11_0, D3D_FEATURE_LEVEL_10_1,
                                                   D3D_FEATURE_LEVEL_10_0};
        hr = D3D11CreateDevice(found.adapter.Get(), D3D_DRIVER_TYPE_UNKNOWN, nullptr, D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                               levels, ARRAYSIZE(levels), D3D11_SDK_VERSION, &device_, nullptr, &context_);
        if (FAILED(hr))
            return hr;
        hr = found.output->DuplicateOutput(device_.Get(), &dup_);
        if (FAILED(hr))
            return hr;
        DXGI_OUTDUPL_DESC desc{};
        dup_->GetDesc(&desc);
        // Rotated outputs deliver an unrotated surface. GDI handles them instead.
        if (desc.Rotation != DXGI_MODE_ROTATION_IDENTITY && desc.Rotation != DXGI_MODE_ROTATION_UNSPECIFIED)
            return DXGI_ERROR_UNSUPPORTED;
        D3D11_TEXTURE2D_DESC tex{};
        tex.Width = box_.right - box_.left;
        tex.Height = box_.bottom - box_.top;
        tex.MipLevels = 1;
        tex.ArraySize = 1;
        tex.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
        tex.SampleDesc.Count = 1;
        tex.Usage = D3D11_USAGE_STAGING;
        tex.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
        return device_->CreateTexture2D(&tex, nullptr, &staging_);
    }

    // Returns S_OK with a new frame, S_FALSE when the desktop is unchanged.
    HRESULT next(std::vector<unsigned char> &frame, UINT timeout) {
        if (!dup_) {
            HRESULT hr = open();
            if (FAILED(hr))
                return hr;
        }
        DXGI_OUTDUPL_FRAME_INFO info{};
        ComPtr<IDXGIResource> resource;
        HRESULT hr = dup_->AcquireNextFrame(timeout, &info, &resource);
        if (hr == DXGI_ERROR_WAIT_TIMEOUT)
            return S_FALSE;
        if (hr == DXGI_ERROR_ACCESS_LOST) {
            dup_.Reset();
            return S_FALSE;
        }
        if (FAILED(hr))
            return hr;
        ComPtr<ID3D11Texture2D> desktop;
        hr = resource.As(&desktop);
        if (SUCCEEDED(hr)) {
            context_->CopySubresourceRegion(staging_.Get(), 0, 0, 0, 0, desktop.Get(), 0, &box_);
            D3D11_MAPPED_SUBRESOURCE map{};
            hr = context_->Map(staging_.Get(), 0, D3D11_MAP_READ, 0, &map);
            if (SUCCEEDED(hr)) {
                const UINT width = box_.right - box_.left, height = box_.bottom - box_.top;
                for (UINT y = 0; y < height; ++y)
                    std::memcpy(&frame[static_cast<size_t>(y) * width * 4],
                                static_cast<unsigned char *>(map.pData) + static_cast<size_t>(y) * map.RowPitch,
                                static_cast<size_t>(width) * 4);
                context_->Unmap(staging_.Get(), 0);
            }
        }
        dup_->ReleaseFrame();
        return hr;
    }

  private:
    const wchar_t *name_;
    D3D11_BOX box_;
    ComPtr<ID3D11Device> device_;
    ComPtr<ID3D11DeviceContext> context_;
    ComPtr<IDXGIOutputDuplication> dup_;
    ComPtr<ID3D11Texture2D> staging_;
};

int capture(const wchar_t *name, long x, long y, long width, long height) {
    if (x < 0 || y < 0 || width < 1 || height < 1)
        return fail("Invalid capture rectangle.", S_OK, kUnavailable);
    D3D11_BOX box{static_cast<UINT>(x), static_cast<UINT>(y), 0, static_cast<UINT>(x + width),
                  static_cast<UINT>(y + height), 1};
    Duplicator duplicator(name, box);
    HRESULT hr = duplicator.open();
    if (FAILED(hr))
        return fail("Desktop Duplication is unavailable for this display.", hr, kUnavailable);

    std::vector<unsigned char> frame(static_cast<size_t>(width) * height * 4, 0);
    bool have_frame = false;
    while (std::getchar() != EOF) {
        // The first frame after (re)opening always arrives; wait for it.
        for (int attempt = 0; attempt < (have_frame ? 1 : 20); ++attempt) {
            hr = duplicator.next(frame, have_frame ? 0 : 100);
            if (hr == S_OK) {
                have_frame = true;
                break;
            }
            if (FAILED(hr) && hr != DXGI_ERROR_ACCESS_DENIED)
                return fail("Desktop Duplication failed.", hr);
            // ACCESS_DENIED: the secure desktop (UAC, lock screen) is showing. Keep the last frame.
        }
        if (std::fwrite(frame.data(), 1, frame.size(), stdout) != frame.size() || std::fflush(stdout) == EOF)
            return fail("The capture pipe closed.");
    }
    return 0;
}

}  // namespace

int wmain(int argc, wchar_t **argv) {
    _setmode(_fileno(stdin), _O_BINARY);
    _setmode(_fileno(stdout), _O_BINARY);
    if (argc == 2 && std::wcscmp(argv[1], L"list") == 0)
        return list_outputs();
    if (argc == 7 && std::wcscmp(argv[1], L"capture") == 0)
        return capture(argv[2], std::wcstol(argv[3], nullptr, 10), std::wcstol(argv[4], nullptr, 10),
                       std::wcstol(argv[5], nullptr, 10), std::wcstol(argv[6], nullptr, 10));
    return fail("Invalid Trofeo Windows helper command.");
}
