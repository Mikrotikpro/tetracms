from django.db import models


class Floor(models.Model):
    """The highest number of keys.json ("keys") and of index.json per release key ("i-…") this site has accepted: older are refused."""

    name = models.CharField(max_length=10, unique=True)
    number = models.PositiveIntegerField(default=0, db_default=0)

    class Meta:
        default_permissions = ()

    def __str__(self):
        return f"{self.name} {self.number}"
