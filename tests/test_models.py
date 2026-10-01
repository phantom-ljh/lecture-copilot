from lecture_copilot.models import Course, CourseStatus


def test_course_defaults_to_created() -> None:
    course = Course(name="Management Accounting")
    assert course.status is CourseStatus.CREATED
    assert course.name == "Management Accounting"
