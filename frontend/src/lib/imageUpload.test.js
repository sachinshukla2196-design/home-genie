import React, { act } from "react";
import { createRoot } from "react-dom/client";

// V6-01: the shared image-upload helper and the shared ImageInput component (admin server-upload path).
const mockPost = jest.fn();
jest.mock("@/lib/api", () => {
  const actual = jest.requireActual("@/lib/api");
  return { ...actual, API: { post: (...a) => mockPost(...a) } };
});
const mockToast = { success: jest.fn(), error: jest.fn() };
jest.mock("sonner", () => ({ toast: mockToast }));
jest.mock("@/context/I18nContext", () => ({ useI18n: () => ({ t: (k) => k }) }));

const { checkImageFile, uploadErrorMessage, postImage, fitForServer, MAX_IMAGE_BYTES } = require("@/lib/imageUpload");
const { ImageInput } = require("@/components/vendor/ImageInput");

globalThis.IS_REACT_ACT_ENVIRONMENT = true;
const file = (type = "image/png", size = 10, name = "a.png") => new File([new Uint8Array(size)], name, { type });
const httpErr = (status, detail) => Object.assign(new Error("Request failed"), { response: { status, data: detail ? { detail } : {} } });

beforeEach(() => { mockPost.mockReset(); mockToast.success.mockReset(); mockToast.error.mockReset(); });

test("file checks: type, empty and size", () => {
  expect(checkImageFile(file())).toBe("");
  expect(checkImageFile(file("image/gif"))).toMatch(/JPG, PNG or WebP/);
  expect(checkImageFile(file("image/png", 0))).toMatch(/empty/);
  expect(checkImageFile({ type: "image/jpeg", size: MAX_IMAGE_BYTES + 1 })).toMatch(/5 MB/);
});

test("error messages are meaningful and prefer the server's explanation", () => {
  expect(uploadErrorMessage(httpErr(503, "Image storage is not configured on this server yet. Please contact support.")))
    .toBe("Image storage is not configured on this server yet. Please contact support.");
  expect(uploadErrorMessage(new Error("Network Error"))).toMatch(/could not reach the server/);
  expect(uploadErrorMessage(httpErr(413))).toMatch(/too large/);
  expect(uploadErrorMessage(httpErr(429))).toMatch(/Too many uploads/);
  expect(uploadErrorMessage(httpErr(401))).toMatch(/sign in again/);
  expect(uploadErrorMessage(httpErr(500))).toBe("Upload failed. Please try again.");
});

test("postImage succeeds only on a confirmed stored URL", async () => {
  mockPost.mockResolvedValueOnce({ data: { url: "https://api.example/api/files/home-genies/profile/u/x.jpg", persisted: true } });
  const data = await postImage("/uploads/profile-photo", file("image/jpeg"), { filename: "photo.jpg" });
  expect(data.persisted).toBe(true);
  const [path, fd] = mockPost.mock.calls[0];
  expect(path).toBe("/uploads/profile-photo");
  expect(fd.get("file").name).toBe("photo.jpg");

  mockPost.mockResolvedValueOnce({ data: {} });
  await expect(postImage("/uploads/profile-photo", file())).rejects.toThrow(/did not confirm/);
  mockPost.mockResolvedValueOnce({ data: { url: ["javascript", "alert(1)"].join(":") } });
  await expect(postImage("/uploads/profile-photo", file())).rejects.toThrow(/did not confirm/);
});

test("small images are sent unchanged", async () => {
  const f = file();
  expect(await fitForServer(f)).toBe(f);
});

function mount(node) {
  const el = document.createElement("div");
  document.body.appendChild(el);
  const root = createRoot(el);
  act(() => root.render(node));
  return { el, unmount: () => act(() => root.unmount()) };
}

async function choose(el, f) {
  const input = el.querySelector('input[type="file"]');
  Object.defineProperty(input, "files", { configurable: true, value: [f] });
  await act(async () => { input.dispatchEvent(new Event("change", { bubbles: true })); });
}

test("ImageInput (admin, no direct upload): uploads through the server and adds the confirmed URL", async () => {
  const onChange = jest.fn();
  mockPost.mockImplementation((path) => Promise.resolve(path === "/admin/uploads/sign"
    ? { data: { configured: false } } : { data: { url: "https://api.example/api/files/home-genies/merchandising/a/b.png" } }));
  const { el, unmount } = mount(<ImageInput admin kind="merchandising" value={[]} max={1} onChange={onChange} testid="m" />);
  await choose(el, file());
  expect(mockPost.mock.calls.map((c) => c[0])).toEqual(["/admin/uploads/sign", "/admin/uploads/image?kind=merchandising"]);
  expect(onChange).toHaveBeenCalledWith(["https://api.example/api/files/home-genies/merchandising/a/b.png"]);
  expect(mockToast.success).toHaveBeenCalled();
  unmount();
});

test("ImageInput (admin): a storage that is not configured shows the server's reason and adds nothing", async () => {
  const onChange = jest.fn();
  mockPost.mockImplementation((path) => (path === "/admin/uploads/sign"
    ? Promise.resolve({ data: { configured: false } })
    : Promise.reject(httpErr(503, "Image storage is not configured on this server yet. Please contact support."))));
  const { el, unmount } = mount(<ImageInput admin kind="product" value={[]} onChange={onChange} testid="p" />);
  await choose(el, file());
  expect(onChange).not.toHaveBeenCalled();
  expect(mockToast.error).toHaveBeenCalledWith("Image storage is not configured on this server yet. Please contact support.");
  expect(el.querySelector('[data-testid="p-upload"]').disabled).toBe(false);     // usable again after the failure
  unmount();
});

test("ImageInput (vendor): an unconfigured signer keeps its translated message", async () => {
  mockPost.mockRejectedValue(httpErr(503, "Image upload is not configured yet."));
  const { el, unmount } = mount(<ImageInput value={[]} onChange={jest.fn()} testid="v" />);
  await choose(el, file());
  expect(mockToast.error).toHaveBeenCalledWith("vx.img.notConfigured");
  unmount();
});
