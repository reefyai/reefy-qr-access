"""Unmodified eager fallback baseline from upstream app source.

reefy-qr-access 0046d217be7480aa8e2d77b9a9f92ab182c7b6ee,
qr_live.py SHA256 c6d1f1904ddd5d450469878c71bc512e08af924b3135ac19567b94b4773e8e03.
"""
def preprocess_variants(crop):
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    h, w = crop.shape[:2]
    variants = [crop]

    blk = max(51, (min(h, w) // 4) | 1)
    adapt = cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                  cv2.THRESH_BINARY, blk, 10)
    variants.append(adapt)

    clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(4, 4))
    clahe_img = clahe.apply(gray)
    _, clahe_otsu = cv2.threshold(clahe_img, 0, 255,
                                  cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    variants.append(clahe_otsu)

    up = cv2.resize(crop, (w * 2, h * 2), interpolation=cv2.INTER_CUBIC)
    variants.append(up)
    variants.append(clahe_img)

    if h > 100 and w > 100:
        down = cv2.resize(crop, (w // 2, h // 2), interpolation=cv2.INTER_AREA)
        variants.append(down)

    blurred = cv2.GaussianBlur(gray, (0, 0), sigmaX=3)
    sharp = cv2.addWeighted(gray, 2.0, blurred, -1.0, 0)
    variants.append(sharp)

    _, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    variants.append(otsu)

    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    glare_mask = cv2.inRange(hsv, (0, 0, 200), (180, 30, 255))
    if cv2.countNonZero(glare_mask) > 0:
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        glare_mask = cv2.dilate(glare_mask, kernel, iterations=2)
        inpainted = cv2.inpaint(crop, glare_mask, 5, cv2.INPAINT_TELEA)
        variants.append(inpainted)

    return variants
