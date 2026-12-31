"""Structured data of a course. Only facts that the page itself shows."""
from cms_core.api import absolute, seo


def course(item, on_sale):
    url = absolute(item.get_absolute_url())
    return {
        "@type": "Course", "@id": url + "#course", "name": item.title, "description": item.meta_description, "url": url,
        "inLanguage": "fa", "provider": {"@id": absolute("/#org")},
        "hasCourseInstance": {
            "@type": "CourseInstance", "courseMode": "Online", "instructor": {"@id": seo.person_id()},
            **({"courseWorkload": f"PT{item.hours}H"} if item.hours else {}),
        },
        **({"image": absolute(item.image.url)} if item.image else {}),
        # The price is in toman in the panel; schema.org only knows the rial.
        "offers": {"@type": "Offer", "category": "Paid", "price": item.price * 10, "priceCurrency": "IRR", "url": url,
                   **({"availability": "https://schema.org/InStock"} if on_sale else {})},
    }
