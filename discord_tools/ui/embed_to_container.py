from __future__ import annotations
from typing import (
    TYPE_CHECKING,
    Any,
    Callable,
    Coroutine,
    Generator,
    Literal,
    Protocol,
    TypeVar,
    overload,
)

import asyncio
import datetime
import secrets
import dataclasses

import aiohttp

import discord
from discord.ext import commands

if TYPE_CHECKING:
    from typing_extensions import TypeAlias, Self, TypeVar

    ViewT = TypeVar("ViewT", bound=discord.ui.LayoutView, default=discord.ui.LayoutView)


ValidMediaType: TypeAlias = (
    "str | Media | discord.MediaGalleryItem | discord.UnfurledMediaItem | discord.ui.Thumbnail[Any] | discord.Asset | discord.File"
)

_CANNOT_USE_BOTH_BUTTON_AND_IMAGES = (
    "Cannot set both `button` or `thumbnail` and `images`. Use one or the other."
)
_CANNOT_USE_BOTH_IMAGE_AND_IMAGES = (
    "Cannot set both `image` and `images`. Use one or the other."
)


class UploadCallable(Protocol):
    def __call__(
        self,
        author_footer: AuthorFooter,
        upload_to: discord.Client | commands.Bot | discord.Guild,
        name: str,
        image: bytes,
    ) -> Coroutine[Any, Any, discord.Emoji]: ...


class DeleteCallable(Protocol):
    def __call__(
        self,
        author_footer: AuthorFooter,
        upload_to: discord.Client | commands.Bot | discord.Guild,
        name: str,
        emoji: discord.Emoji,
    ) -> Coroutine[Any, Any, Any]: ...


class GetEmojiCallable(Protocol):
    def __call__(
        self,
        icon: Media,
    ) -> (
        Coroutine[Any, Any, str | discord.Emoji | discord.PartialEmoji]
        | str
        | discord.Emoji
        | discord.PartialEmoji
    ): ...


@dataclasses.dataclass(kw_only=True)
class IconOptions:
    enabled: bool = True
    timestamp_prefix: str = " | "
    upload_to: discord.Client | commands.Bot | discord.Guild | None = None
    delete_after: float | int | None = 10.0
    emoji_name: str | None = None
    emoji_name_length: int = 8
    emoji_name_prefix: str = "embed_icon_"
    emoji_name_suffix: str = ""
    session: aiohttp.ClientSession | None = None
    get_emoji_callable: GetEmojiCallable | None = None
    get_name_callable: Callable[[Media], Coroutine[Any, Any, str] | str] | None = None
    upload_callable: UploadCallable | None = None
    delete_callable: DeleteCallable | None = None

    async def get_session(self) -> aiohttp.ClientSession:
        if self.session:
            return self.session

        self.session = aiohttp.ClientSession()
        return self.session

    def __schedule_emoji_deletion(
        self,
        *,
        delete_after: float | int,
        author_footer: AuthorFooter,
        emoji: discord.Emoji,
    ) -> None:
        async def delete_emoji():
            await asyncio.sleep(delete_after)
            try:
                await self.delete(author_footer, emoji)
            except Exception:
                pass

        asyncio.create_task(delete_emoji())

    async def __get_emoji_name(self, icon: Media) -> str:
        if self.get_name_callable:
            return await discord.utils.maybe_coroutine(self.get_name_callable, icon)

        return (
            self.emoji_name
            or f"{self.emoji_name_prefix}{secrets.token_hex(self.emoji_name_length)}{self.emoji_name_suffix}"
        )

    async def upload(
        self,
        object: AuthorFooter,
        icon: Media,
    ) -> discord.Emoji | discord.PartialEmoji | str | None:
        if not self.enabled or not self.upload_to:
            return None

        if self.get_emoji_callable:
            return await discord.utils.maybe_coroutine(self.get_emoji_callable, icon)

        session = await self.get_session()
        name = await self.__get_emoji_name(icon)

        async with session.get(icon.url) as resp:
            resp.raise_for_status()

            image = await resp.read()

            if self.upload_callable:
                emoji = await self.upload_callable(
                    author_footer=object,
                    upload_to=self.upload_to,
                    name=name,
                    image=image,
                )
            else:
                meth = (
                    self.upload_to.create_custom_emoji
                    if isinstance(self.upload_to, discord.Guild)
                    else self.upload_to.create_application_emoji
                )
                emoji = await meth(name=name, image=image)

        if self.delete_after and self.delete_after > 0:
            self.__schedule_emoji_deletion(
                delete_after=self.delete_after,
                author_footer=object,
                emoji=emoji,
            )

        return emoji

    async def delete(
        self,
        object: AuthorFooter,
        emoji: discord.Emoji,
    ) -> None:
        if not self.enabled or not self.upload_to:
            return None

        if self.delete_callable:
            return await self.delete_callable(
                author_footer=object,
                upload_to=self.upload_to,
                name=emoji.name,
                emoji=emoji,
            )

        await emoji.delete()


class AuthorFooter:
    def __init__(
        self,
        *,
        text: str,
        icon: ValidMediaType | None = None,
        timestamp_prefix: str | None = None,
    ) -> None:
        self.text: str = text

        self.icon: Media | str | None = None
        if isinstance(icon, str) and not icon.startswith("https://"):
            self.icon = icon
        else:
            self.icon = Media.to_self(icon)

        self.timestamp_prefix: str | None = timestamp_prefix

        self.__loaded_icon: str | discord.Emoji | discord.PartialEmoji | None = None

    async def _load_icon(self, options: IconOptions) -> None:
        if self.__loaded_icon or not self.icon:
            return

        if isinstance(self.icon, str):
            self.__loaded_icon = self.icon
            return

        emoji = await options.upload(self, self.icon)
        if emoji:
            self.__loaded_icon = emoji

    async def to_item(
        self,
        options: IconOptions,
        *,
        timestamp: str | None = None,
    ) -> discord.ui.TextDisplay[Any]:
        base = self.text

        if self.icon and not self.__loaded_icon:
            await self._load_icon(options)

        if self.__loaded_icon:
            base = f"{self.__loaded_icon} {base}"

        if timestamp:
            base += f"{self.timestamp_prefix or options.timestamp_prefix}{timestamp}"

        return discord.ui.TextDisplay(f"-# {base}")


class Media:
    """Represents a media item such as an image or thumbnail.

    Parameters
    ----------
    url: :class:`str`
        The URL of the media.
    description: :class:`str` | None
        The description of the media.
    spoiler: :class:`bool`
        Whether the media is a spoiler.
    """

    def __init__(
        self,
        *,
        url: str,
        description: str | None = None,
        spoiler: bool = False,
    ) -> None:
        self.url: str = url
        self.description: str | None = description
        self.spoiler: bool = spoiler

    def __eq__(self, other: Media | str) -> bool:
        if isinstance(other, str):
            return self.url == other

        if not isinstance(other, Media):
            return False

        return (
            self.url == other.url
            and self.description == other.description
            and self.spoiler == other.spoiler
        )

    def __ne__(self, other: Media) -> bool:
        return not self.__eq__(other)

    @overload
    def to_item(
        self, *, title: str | None = ..., description: str | None = ...
    ) -> discord.ui.Section[Any]: ...

    @overload
    def to_item(
        self,
    ) -> discord.ui.MediaGallery[Any]: ...

    def to_item(
        self, *, title: str | None = None, description: str | None = None
    ) -> discord.ui.MediaGallery[Any] | discord.ui.Section[Any]:
        """Converts the media to a :class:`discord.ui` item.

        Parameters
        ----------
        title: :class:`str` | None
            An optional title if used as a thumbnail.
        description: :class:`str` | None
            An optional description if used as a thumbnail.

        Returns
        -------
        :class:`discord.ui.MediaGallery[Any]` | :class:`discord.ui.Section[Any]`
            A MediaGallery if no title or description is provided, otherwise a Section with a Thumbnail accessory
            and the title and/or description as TextDisplay components.
        """
        if not any([title, description]):
            return self.images_as_gallery([self])

        section = discord.ui.Section[Any](
            accessory=discord.ui.Thumbnail(
                media=self.url, description=self.description, spoiler=self.spoiler
            ),
        )
        if title:
            section.add_item(discord.ui.TextDisplay(title))
        if description:
            section.add_item(discord.ui.TextDisplay(description))

        return section

    @staticmethod
    def images_as_gallery(images: list[Media]) -> discord.ui.MediaGallery[Any]:
        """Converts a list of media items to a :class:`discord.ui.MediaGallery`.

        This is the equivalent of:

        .. code-block:: python

            gallery = discord.ui.MediaGallery()
            for media in images:
                gallery.add_item(
                    discord.MediaGalleryItem(
                        media=media.url,
                        description=media.description,
                        spoiler=media.spoiler,
                    )
                )
            return gallery

        Parameters
        ----------
        images: list[:class:`Media`]
            The list of media items to convert.

        Returns
        -------
        :class:`discord.ui.MediaGallery`
            The media gallery.
        """
        return discord.ui.MediaGallery(
            *[
                discord.MediaGalleryItem(
                    media=image.url,
                    description=image.description,
                    spoiler=image.spoiler,
                )
                for image in images
            ]
        )

    @overload
    @classmethod
    def to_self(
        cls,
        media: Literal[None],
        description: str | None = ...,
        spoiler: bool = ...,
    ) -> None: ...

    @overload
    @classmethod
    def to_self(
        cls,
        media: ValidMediaType,
        description: str | None = ...,
        spoiler: bool = ...,
    ) -> Self: ...

    @classmethod
    def to_self(
        cls,
        media: ValidMediaType | None,
        description: str | None = None,
        spoiler: bool = False,
    ) -> Self | None:
        """Converts various media types to a :class:`Media` instance.

        Parameters
        ----------
        media: str | Media | discord.MediaGalleryItem | discord.UnfurledMediaItem | discord.ui.Thumbnail[Any] | discord.Asset | discord.File | None
            The media to convert. If `None`, returns `None`.
        description: :class:`str` | None
            The description of the media.
        spoiler: :class:`bool`
            Whether the media is a spoiler.

        Returns
        -------
        :class:`Media` | None
            The converted media instance.
        """
        if media is None:
            return None

        if isinstance(media, cls):
            return media

        kwargs: dict[str, Any] = {
            "description": description,
            "spoiler": spoiler,
        }

        if isinstance(media, str):
            kwargs["url"] = media
        elif isinstance(media, discord.File):
            kwargs["url"] = media.uri
        elif isinstance(media, (discord.MediaGalleryItem, discord.ui.Thumbnail)):
            kwargs["url"] = media.media.url
            kwargs["description"] = media.description or description
            kwargs["spoiler"] = media.spoiler or spoiler
        elif isinstance(media, (discord.UnfurledMediaItem, discord.Asset)):
            kwargs["url"] = media.url
        else:
            raise ValueError(f"Invalid media item type: {type(media)}")

        if not kwargs.get("url"):
            return None

        return cls(**kwargs)


class Field:
    """A field to be used in a :class:`ContainerEmbed`.

    Parameters
    ----------
    name: :class:`str`
        The name of the field. This is prefixed with `### ` to mimic embed field name style as a bold header.
    value: :class:`str`
        The value of the field.
    button: :class:`discord.ui.Button` | None
        An optional button to display on the left side of the field. This cannot be used with `images` or `thumbnail`.
    thumbnail: str | Media | discord.MediaGalleryItem | discord.UnfurledMediaItem | discord.ui.Thumbnail[Any] | discord.Asset | discord.File | None
        An optional thumbnail to display on the right side of the field. This cannot be used with `button` or `images`.
    images: list[str | Media | discord.MediaGalleryItem | discord.UnfurledMediaItem | discord.ui.Thumbnail[Any] | discord.Asset | discord.File] | None
        A list of images to display in a gallery below the field value. This cannot be used with `button` or `thumbnail`.
    add_separator: :class:`bool`
        Whether to add a separator below the field. This is `True` by default.
    separator_visible: :class:`bool`
        Whether the separator is visible. This is `True` by default.
    separator_spacing: :class:`discord.SeparatorSpacing`
        The spacing of the separator. This is `discord.SeparatorSpacing.small` by default.
    """

    @overload
    def __init__(
        self,
        *,
        name: str,
        value: str,
        images: list[ValidMediaType] | None = ...,
        add_separator: Literal[True] = ...,
        separator_visible: bool = ...,
        separator_spacing: discord.SeparatorSpacing = ...,
    ) -> None: ...

    @overload
    def __init__(
        self,
        *,
        name: str,
        value: str,
        images: list[ValidMediaType] | None = ...,
        add_separator: Literal[False] = ...,
    ) -> None: ...

    @overload
    def __init__(
        self,
        *,
        name: str,
        value: str,
        add_separator: Literal[True] = ...,
        separator_visible: bool = ...,
        separator_spacing: discord.SeparatorSpacing = ...,
        button: discord.ui.Button[Any] | None = ...,
        thumbnail: ValidMediaType | None = ...,
    ) -> None: ...

    @overload
    def __init__(
        self,
        *,
        name: str,
        value: str,
        add_separator: Literal[True] = ...,
        button: discord.ui.Button[Any] | None = ...,
        thumbnail: ValidMediaType | None = ...,
    ) -> None: ...

    @overload
    def __init__(
        self,
        *,
        name: str,
        value: str,
        button: discord.ui.Button[Any] | None = ...,
        thumbnail: ValidMediaType | None = ...,
        images: list[ValidMediaType] | None = ...,
        add_separator: bool = ...,
        separator_visible: bool = ...,
        separator_spacing: discord.SeparatorSpacing = ...,
    ) -> None: ...

    __slots__ = (
        "name",
        "value",
        "button",
        "thumbnail",
        "images",
        "add_separator",
        "separator_visible",
        "separator_spacing",
    )

    def __init__(
        self,
        *,
        name: str,
        value: str,
        button: discord.ui.Button[Any] | None = None,
        thumbnail: ValidMediaType | None = None,
        images: list[ValidMediaType] | None = None,
        add_separator: bool = True,
        separator_visible: bool = True,
        separator_spacing: discord.SeparatorSpacing = discord.SeparatorSpacing.small,
    ) -> None:
        if any([button, thumbnail]) and images:
            raise ValueError(_CANNOT_USE_BOTH_BUTTON_AND_IMAGES)

        self.name: str = str(name)
        self.value: str = str(value)
        self.add_separator: bool = add_separator
        self.separator_visible: bool = separator_visible
        self.separator_spacing: discord.SeparatorSpacing = separator_spacing

        self.button: discord.ui.Button[Any] | None = button
        self.thumbnail: Media | None = Media.to_self(thumbnail)

        self.images: list[Media] = (
            [Media.to_self(image) for image in images] if images else []
        )

    def edit(
        self,
        *,
        name: str = discord.utils.MISSING,
        value: str = discord.utils.MISSING,
        add_separator: bool = discord.utils.MISSING,
        separator_visible: bool = discord.utils.MISSING,
        separator_spacing: discord.SeparatorSpacing = discord.utils.MISSING,
        button: discord.ui.Button[Any] | None = discord.utils.MISSING,
        thumbnail: ValidMediaType | None = discord.utils.MISSING,
        images: list[ValidMediaType] | None = discord.utils.MISSING,
    ) -> Self:
        """Edits the field with the provided attributes."""

        if name is not discord.utils.MISSING:
            self.name = str(name)
        if value is not discord.utils.MISSING:
            self.value = str(value)
        if add_separator is not discord.utils.MISSING:
            if not isinstance(add_separator, bool):
                raise TypeError("add_separator must be a boolean")

            self.add_separator = add_separator
        if separator_visible is not discord.utils.MISSING:
            if not isinstance(separator_visible, bool):
                raise TypeError("separator_visible must be a boolean")

            self.separator_visible = separator_visible
        if separator_spacing is not discord.utils.MISSING:
            if not isinstance(separator_spacing, discord.SeparatorSpacing):
                raise TypeError("separator_spacing must be a SeparatorSpacing")

            self.separator_spacing = separator_spacing
        if images is not discord.utils.MISSING:
            if any([self.button, self.thumbnail]):
                raise ValueError(_CANNOT_USE_BOTH_BUTTON_AND_IMAGES)

            if not images:
                self.images = []
            else:
                if not isinstance(images, list):
                    raise TypeError("images must be a list of valid media types")

                self.images = [Media.to_self(image) for image in images]
        if thumbnail is not discord.utils.MISSING:
            if any([self.button, self.images]):
                raise ValueError(_CANNOT_USE_BOTH_BUTTON_AND_IMAGES)

            self.thumbnail = Media.to_self(thumbnail)
        if button is not discord.utils.MISSING:
            if any([self.thumbnail, self.images]):
                raise ValueError(_CANNOT_USE_BOTH_BUTTON_AND_IMAGES)

            if not isinstance(button, discord.ui.Button):
                raise TypeError("button must be a discord.ui.Button")

            self.button = button

        return self

    def set_button(self, button: discord.ui.Button[Any], /) -> Self:
        """Sets the button for the field.

        Parameters
        ----------
        button: :class:`discord.ui.Button`
            The button to set.

        Returns
        -------
        :class:`Field`
            The field instance.

        Raises
        ------
        ValueError
            If the field already has a thumbnail or images set.
        TypeError
            If the button is not a :class:`discord.ui.Button`.
        """
        if any([self.thumbnail, self.images]):
            raise ValueError(_CANNOT_USE_BOTH_BUTTON_AND_IMAGES)

        self.button = button
        return self

    def set_thumbnail(self, thumbnail: ValidMediaType) -> Self:
        """Sets the thumbnail for the field.

        Parameters
        ----------
        thumbnail: :class:`ValidMedia
            The thumbnail to set.

        Returns
        -------
        :class:`Field`
            The field instance.

        Raises
        ------
        ValueError
            If the field already has a button or images set.
        TypeError
            If the thumbnail is not a valid media type.
        """
        if any([self.button, self.images]):
            raise ValueError(_CANNOT_USE_BOTH_BUTTON_AND_IMAGES)

        self.thumbnail = Media.to_self(thumbnail)
        return self

    def add_image(self, image: ValidMediaType, /) -> Self:
        """Adds an image to the field.

        Parameters
        ----------
        image: str | Media | discord.MediaGalleryItem | discord.UnfurledMediaItem | discord.ui.Thumbnail[Any] | discord.Asset | discord.File
            The image to add.

        Returns
        -------
        :class:`Field`
            The field instance.

        Raises
        ------
        ValueError
            If the field already has a button or thumbnail set.
        TypeError
            If the image is not a valid media type.
        """
        if any([self.button, self.thumbnail]):
            raise ValueError(_CANNOT_USE_BOTH_BUTTON_AND_IMAGES)

        self.images.append(Media.to_self(image))
        return self

    def set_separator(
        self,
        *,
        add: bool,
        visible: bool = True,
        spacing: discord.SeparatorSpacing = discord.SeparatorSpacing.small,
    ) -> Self:
        """Sets the separator for the field.

        Parameters
        ----------
        add: :class:`bool`
            Whether to add a separator. Set to `False` to remove the separator.
        visible: :class:`bool`
            Whether the separator is visible.
        spacing: :class:`discord.SeparatorSpacing`
            The spacing of the separator.

        Returns
        -------
        :class:`Field`
            The field instance.
        """
        self.add_separator = add
        self.separator_visible = visible
        self.separator_spacing = spacing
        return self

    @property
    def separator(self) -> discord.ui.Separator[Any] | None:
        """The separator for the field.

        Returns
        -------
        :class:`discord.ui.Separator`
            The separator instance, or `None` if ``add_separator`` is `False`.
        """
        if not self.add_separator:
            return None
        return discord.ui.Separator(
            visible=self.separator_visible, spacing=self.separator_spacing
        )

    def get_contents(self) -> list[discord.ui.TextDisplay[Any]]:
        """The contents of the field as a list of :class:`discord.ui.TextDisplay`.

        Returns
        -------
        list[discord.ui.TextDisplay]
            A list containing the (prefixed) name and value as TextDisplay components.
        """
        return [
            discord.ui.TextDisplay(f"### {self.name}"),
            discord.ui.TextDisplay(self.value),
        ]

    def to_items(
        self,
    ) -> list[
        discord.ui.TextDisplay[Any]
        | discord.ui.MediaGallery[Any]
        | discord.ui.Separator[Any]
        | discord.ui.Section[Any]
    ]:
        """Converts the field to a list of :class:`discord.ui` items.

        Returns
        -------
        list[discord.ui.TextDisplay | discord.ui.Separator | discord.ui.Section]
            The list of items representing the field.

            If none of `button`, `thumbnail`, or `images` are set, this will return
            a list containing the (prefixed) name and value as TextDisplay components.

            If `button` or `thumbnail` is set, it will return a Section with the
            (prefixed) name and value, and the button or thumbnail as an accessory.

            If `images` is set, it will return the (prefixed) name and value as
            TextDisplay components followed by a MediaGallery containing the images.

            If `add_separator` is `True`, a Separator will be appended to the end of the list.
        """
        items: list[Any] = []
        if not any([self.button, self.thumbnail]):
            items.extend(self.get_contents())
            if self.images:
                items.append(Media.images_as_gallery(self.images))
        else:
            if self.thumbnail:
                items.append(
                    self.thumbnail.to_item(
                        title=f"### {self.name}", description=self.value
                    )
                )
            elif self.button:
                section = discord.ui.Section[Any](
                    *self.get_contents(), accessory=self.button
                )
                items.append(section)

        if self.separator:
            items.append(self.separator)

        return items


class ContainerEmbed:
    """A class that mimics the layout of a :class:`discord.Embed` but uses
    :class:`discord.ui.Container` and other supported UI components.

    This is intended as a drop-in replacement for :class:`discord.Embed`,
    providing more flexibility and supporting all features of :class:`discord.ui.Container`.

    All parameters are optional and can be set at any time. If a parameter is not set,
    it will simply not be included in the final container.

    Example
    -------

    Parameters
    ----------
    title: :class:`str` | None
        The title, prefixed with `## ` to mimic embed title style as a bold header.
    url: :class:`str` | None
        The URL for the title. If provided, the title will be a hyperlink.
    description: :class:`str` | None
        The description shown below the title.
    color: :class:`discord.Color` | None
        The color of the embed, used as the :attr:`.Container.accent_color`.
    colour: :class:`discord.Color` | None
        Alias for `color`.
    timestamp: :class:`str` | :class:`datetime.datetime` | None
        Timestamp shown in the footer. If a datetime, formatted as `DD/MM/YYYY HH:MM`.
    footer: :class:`str` | :class:`AuthorFooter` | None
        Footer text or :class:`AuthorFooter` instance.
    author: :class:`str` | :class:`AuthorFooter` | None
        Author text or :class:`AuthorFooter` instance.
    thumbnail: str | Media | discord.MediaGalleryItem | discord.UnfurledMediaItem | discord.ui.Thumbnail[Any] | discord.Asset | discord.File | None
        Thumbnail media for the embed.
    image: str | Media | discord.MediaGalleryItem | discord.UnfurledMediaItem | discord.ui.Thumbnail[Any] | discord.Asset | discord.File | None
        Main image media for the embed. Cannot be used with `images`.
    images: list[str | Media | discord.MediaGalleryItem | discord.UnfurledMediaItem | discord.ui.Thumbnail[Any] | discord.Asset | discord.File] | None
        List of images for a gallery. Cannot be used with `image`.
    fields: list[Field] | None
        List of fields to display in the embed.
    client: discord.Client | commands.Bot | None
        Discord client or bot instance for emoji/media handling.
    """

    def __init__(
        self,
        *,
        title: str | None = None,
        url: str | None = None,
        description: str | None = None,
        color: discord.Color | None = discord.utils.MISSING,
        colour: discord.Color | None = discord.utils.MISSING,
        timestamp: str | datetime.datetime | None = None,
        footer: str | AuthorFooter | None = None,
        author: str | AuthorFooter | None = None,
        thumbnail: ValidMediaType | None = None,
        image: ValidMediaType | None = None,
        images: list[ValidMediaType] | None = None,
        fields: list[Field] | None = None,
        icon_options: IconOptions = discord.utils.MISSING,
    ) -> None:
        super().__init__()
        self.__icon_options = icon_options or IconOptions()

        if image and images:
            raise ValueError(_CANNOT_USE_BOTH_IMAGE_AND_IMAGES)

        self.title = title
        self.url = url
        self.timestamp = timestamp
        self.description = description
        self.color = color if color else colour if colour else None
        self.footer = footer
        self.author = author
        self.thumbnail = thumbnail
        self.image = image
        self.images = images

        self._fields: list[Field] = []

        if fields:
            self.fields = fields

    async def to_container(self) -> discord.ui.Container[Any]:
        """Constructs the container representation of the embed.

        Also see :meth:`as_view`.

        Returns
        -------
        :class:`discord.ui.Container`
            The constructed container.
        """
        container = discord.ui.Container[Any](
            accent_color=(
                self.color
                if self.color is not discord.utils.MISSING
                else discord.Color.default()
            )
        )

        title = self.__get_title()
        timestamp = self.__get_timestamp()

        if self.author:
            container.add_item(await self.author.to_item(self.__icon_options))
        if self.thumbnail:
            container.add_item(
                self.thumbnail.to_item(title=title, description=self.description)
            )
        else:
            if title:
                container.add_item(discord.ui.TextDisplay(title))
            if self.description:
                container.add_item(discord.ui.TextDisplay(self.description))

        if self.fields:
            for field in self.fields:
                for component in field.to_items():
                    container.add_item(component)

        if self.image:
            container.add_item(self.image.to_item())
        elif self.images:
            container.add_item(Media.images_as_gallery(self.images))

        if self.footer:
            container.add_item(
                await self.footer.to_item(self.__icon_options, timestamp=timestamp)
            )
        elif timestamp:
            container.add_item(discord.ui.TextDisplay(timestamp))

        return container

    @overload
    async def as_view(
        self, cls: type[ViewT], *, timeout: float | int | None = ...
    ) -> ViewT: ...

    @overload
    async def as_view(
        self,
    ) -> discord.ui.LayoutView: ...

    async def as_view(
        self,
        cls: type[ViewT] = discord.utils.MISSING,
        *,
        timeout: float | int | None = discord.utils.MISSING,
    ) -> ViewT | discord.ui.LayoutView:
        """Constructs a :class:`discord.ui.LayoutView` containing the embed container.

        Also see :meth:`to_container`.

        Parameters
        ----------
        cls: Type[:class:`discord.ui.LayoutView`]
            The view class to instantiate. Must be a subclass of :class:`discord.ui.LayoutView`.
            If not provided, defaults to :class:`discord.ui.LayoutView`.

        Returns
        -------
        :class:`discord.ui.LayoutView`
            The constructed view containing the embed container.
        """
        if cls is not discord.utils.MISSING:
            if not issubclass(cls, discord.ui.LayoutView):
                raise TypeError("cls must be a subclass of discord.ui.LayoutView")

            view_class = cls
        else:
            view_class = discord.ui.LayoutView

        if timeout is not discord.utils.MISSING:
            view = view_class(timeout=timeout)
        else:
            view = view_class()

        container = await self.to_container()
        view.add_item(container)
        return view

    def __await__(self) -> Generator[Any, None, discord.ui.LayoutView]:
        return self.as_view().__await__()

    @classmethod
    def from_embed(
        cls,
        embed: discord.Embed,
        /,
        *,
        icon_options: IconOptions = discord.utils.MISSING,
    ) -> Self:
        instance = cls(
            icon_options=icon_options,
            title=embed.title,
            description=embed.description,
            color=embed.color,
            footer=(
                AuthorFooter(text=embed.footer.text, icon=embed.footer.icon_url)
                if embed.footer.text
                else None
            ),
            author=(
                AuthorFooter(text=embed.author.name, icon=embed.author.icon_url)
                if embed.author.name
                else None
            ),
            thumbnail=(Media(url=embed.thumbnail.url) if embed.thumbnail.url else None),
            image=(Media(url=embed.image.url) if embed.image.url else None),
            url=embed.url,
            timestamp=embed.timestamp,
        )
        return instance

    def __get_title(self) -> str | None:
        title = self.title
        if not title:
            return None

        url = self.url

        if url:
            return f"## [{title}]({url})"

        return f"## {title}"

    def __get_timestamp(self) -> str | None:
        timestamp = self.timestamp
        if not timestamp:
            return None

        if isinstance(timestamp, datetime.datetime):
            return timestamp.strftime("%d/%m/%Y %H:%M")

        return timestamp

    @property
    def title(self) -> str | None:
        return getattr(self, "_title", None)

    @title.setter
    def title(self, value: str | None) -> None:
        if value is None:
            self._title = None
        else:
            self._title = str(value)

    @property
    def description(self) -> str | None:
        return getattr(self, "_description", None)

    @description.setter
    def description(self, value: str | None) -> None:
        if value is None:
            self._description = None
        else:
            self._description = str(value)

    @property
    def color(self) -> discord.Color | None:
        return getattr(self, "_color", None)

    @color.setter
    def color(self, value: discord.Color | int | None) -> None:
        if value is None:
            self._color = None
        elif isinstance(value, discord.Color):
            self._color = value
        elif isinstance(value, int):
            self._color = discord.Color(value)
        else:
            raise TypeError(
                "Invalid type for color. Expected discord.Color, int or None."
            )

    colour = color

    @property
    def timestamp(self) -> datetime.datetime | None:
        return getattr(self, "_timestamp", None)

    @timestamp.setter
    def timestamp(self, value: str | datetime.datetime | None) -> None:
        if value is None:
            self._timestamp = None
        else:
            if isinstance(value, str):
                self._timestamp = datetime.datetime.fromisoformat(value)
            elif isinstance(value, datetime.datetime):
                self._timestamp = value
            else:
                raise TypeError(
                    "Invalid type for timestamp. Expected str, datetime.datetime or None."
                )

    @property
    def url(self) -> str | None:
        return getattr(self, "_url", None)

    @url.setter
    def url(self, value: str | None) -> None:
        if value is None:
            self._url = None
        else:
            self._url = str(value)

    @property
    def author(self) -> AuthorFooter | None:
        return getattr(self, "_author", None)

    @author.setter
    def author(self, value: str | AuthorFooter | None) -> None:
        if value is None:
            self._author = None
        elif isinstance(value, AuthorFooter):
            self._author = value
        else:
            self._author = AuthorFooter(text=value)

    @property
    def footer(self) -> AuthorFooter | None:
        return getattr(self, "_footer", None)

    @footer.setter
    def footer(self, value: str | AuthorFooter | None) -> None:
        if value is None:
            self._footer = None
        elif isinstance(value, AuthorFooter):
            self._footer = value
        else:
            self._footer = AuthorFooter(text=value)

    @property
    def image(self) -> Media | None:
        return getattr(self, "_image", None)

    @image.setter
    def image(
        self,
        value: ValidMediaType | None,
    ) -> None:
        if value is None:
            self._image = None
        else:
            if self.images:
                raise ValueError(_CANNOT_USE_BOTH_IMAGE_AND_IMAGES)
            self._image = Media.to_self(value)

    @property
    def images(self) -> list[Media]:
        return getattr(self, "_images", [])

    @images.setter
    def images(self, value: list[ValidMediaType] | None) -> None:
        if value is None:
            self._images = []
        else:
            if self.image:
                raise ValueError(_CANNOT_USE_BOTH_IMAGE_AND_IMAGES)
            self._images = [Media.to_self(item) for item in value]

    @property
    def thumbnail(self) -> Media | None:
        return getattr(self, "_thumbnail", None)

    @thumbnail.setter
    def thumbnail(
        self,
        value: ValidMediaType | None,
    ) -> None:
        if value is None:
            self._thumbnail = None
        else:
            self._thumbnail = Media.to_self(value)

    @property
    def fields(self) -> list[Field]:
        return getattr(self, "_fields", [])

    @fields.setter
    def fields(self, value: list[Field]) -> None:
        if not value:
            self._fields = []
            return

        if not isinstance(value, list):
            raise TypeError("fields must be a list of Field instances.")

        if not all(isinstance(field, Field) for field in value):
            raise TypeError("All items in fields must be instances of Field.")

        self._fields = value

    def set_image(
        self,
        media: ValidMediaType | None = discord.utils.MISSING,
        *,
        description: str | None = None,
        spoiler: bool = False,
        url: str | None = discord.utils.MISSING,
    ) -> Self:
        media = url or media

        if media is discord.utils.MISSING:
            raise ValueError(
                "You must provide a media to set as image or None to remove it."
            )

        if not media:
            self._image = None
            return self

        if self.images:
            raise ValueError(_CANNOT_USE_BOTH_IMAGE_AND_IMAGES)

        self._image = Media.to_self(media, description=description, spoiler=spoiler)
        return self

    def add_image(
        self,
        media: ValidMediaType,
        *,
        description: str | None = None,
        spoiler: bool = False,
    ) -> Self:
        if self.image:
            raise ValueError(_CANNOT_USE_BOTH_IMAGE_AND_IMAGES)
        self._images.append(
            Media.to_self(media, description=description, spoiler=spoiler)
        )
        return self

    def remove_image(self, item: int | Media | str) -> Self:
        """Removes an image from the images list by index, Media instance, or URL.

        Parameters
        ----------
        item: int | Media | str
            The index, Media instance, or URL of the image to remove.

        Returns
        -------
        :class:`ContainerEmbed`
            The embed instance.

        Raises
        ------
        TypeError
            If called when `image` is set instead of `images`.
        """
        if self.image:
            raise TypeError(
                "Cannot remove an image when 'image' is set; use set_image(None) instead."
            )

        if isinstance(item, int):
            if 0 <= item < len(self._images):
                del self._images[item]
            return self

        for i, image in enumerate(self._images):
            if image == item:
                del self._images[i]
                break
        return self

    def set_thumbnail(
        self,
        media: ValidMediaType | None = discord.utils.MISSING,
        *,
        description: str | None = None,
        spoiler: bool = False,
        url: str | None = discord.utils.MISSING,
    ) -> Self:
        media = url or media
        if media is discord.utils.MISSING:
            raise ValueError(
                "You must provide a media to set as thumbnail or None to remove it."
            )

        if not media:
            self._thumbnail = None
            return self

        self._thumbnail = Media.to_self(media, description=description, spoiler=spoiler)
        return self

    def set_footer(
        self,
        *,
        text: str | None = discord.utils.MISSING,
        icon: ValidMediaType | None = None,
        # compat with discord.Embed
        icon_url: ValidMediaType | None = discord.utils.MISSING,
    ) -> Self:
        if text is discord.utils.MISSING:
            raise ValueError(
                "You must provide text for the footer or None to remove the it."
            )

        icon = icon_url or icon
        if not text:
            self._footer = None
            return self

        self._footer = AuthorFooter(text=text, icon=icon)
        return self

    def set_author(
        self,
        *,
        text: str | None = discord.utils.MISSING,
        icon: ValidMediaType | None = None,
        # compat with discord.Embed
        name: str | None = discord.utils.MISSING,
        icon_url: ValidMediaType | None = discord.utils.MISSING,
    ) -> Self:
        text = name or text
        icon = icon_url or icon

        if text is discord.utils.MISSING:
            raise ValueError(
                "You must provide text for the author or None to remove it."
            )

        if not text:
            self._author = None
            return self

        self._author = AuthorFooter(text=text, icon=icon)
        return self

    def append_field(self, field: Field) -> Self:
        if not isinstance(field, Field):
            raise TypeError("field must be an instance of Field.")
        self._fields.append(field)
        return self

    def clear_fields(self) -> Self:
        self._fields.clear()
        return self

    def add_field(
        self,
        *,
        name: str,
        value: str,
        add_separator: bool = True,
        separator_visible: bool = True,
        separator_spacing: discord.SeparatorSpacing = discord.SeparatorSpacing.small,
        button: discord.ui.Button[Any] | None = None,
        thumbnail: ValidMediaType | None = None,
        images: list[ValidMediaType] | None = None,
        inline: bool = False,
    ) -> Self:
        return self.append_field(
            Field(
                name=name,
                value=value,
                add_separator=add_separator,
                separator_visible=separator_visible,
                separator_spacing=separator_spacing,
                button=button,
                thumbnail=thumbnail,
                images=images,
            )
        )

    def insert_field_at(
        self,
        index: int,
        *,
        name: str,
        value: str,
        add_separator: bool = True,
        separator_visible: bool = True,
        separator_spacing: discord.SeparatorSpacing = discord.SeparatorSpacing.small,
        button: discord.ui.Button[Any] | None = None,
        thumbnail: ValidMediaType | None = None,
        images: list[ValidMediaType] | None = None,
        inline: bool = False,
    ) -> Self:
        field = Field(
            name=name,
            value=value,
            add_separator=add_separator,
            separator_visible=separator_visible,
            separator_spacing=separator_spacing,
            button=button,
            thumbnail=thumbnail,
            images=images,
        )

        try:
            self._fields.insert(index, field)
        except AttributeError:
            self._fields = [field]

        return self

    def remove_field(self, index: int) -> Self:
        try:
            del self._fields[index]
        except (AttributeError, IndexError):
            pass

        return self

    def set_field_at(
        self,
        index: int,
        *,
        name: str = discord.utils.MISSING,
        value: str = discord.utils.MISSING,
        add_separator: bool = discord.utils.MISSING,
        separator_visible: bool = discord.utils.MISSING,
        separator_spacing: discord.SeparatorSpacing = discord.utils.MISSING,
        button: discord.ui.Button[Any] | None = discord.utils.MISSING,
        thumbnail: ValidMediaType | None = discord.utils.MISSING,
        images: list[ValidMediaType] | None = discord.utils.MISSING,
        inline: bool = discord.utils.MISSING,
    ) -> Self:
        try:
            field = self._fields[index]
        except (TypeError, IndexError, AttributeError):
            raise IndexError("field index out of range")

        field.edit(
            name=name,
            value=value,
            add_separator=add_separator,
            separator_visible=separator_visible,
            separator_spacing=separator_spacing,
            button=button,
            thumbnail=thumbnail,
            images=images,
        )
        return self
